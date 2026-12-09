from __future__ import annotations

import csv
import json
import tempfile
from dataclasses import asdict
from pathlib import Path
from threading import Event
from xml.etree import ElementTree as ET

from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from . import APP_NAME, APP_TITLE, __version__
from .artwork import check_cancel
from .export import commit_files, safe_name
from .models import DigitizeError, Progress
from .vectorize import VectorResult

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def _path_data(shape):
    sections = []
    for ring in (shape.exterior, *shape.interiors):
        points = list(ring.coords)
        sections.append(f"M{points[0][0]:.3f},{points[0][1]:.3f}")
        sections.extend(f"L{x:.3f},{y:.3f}" for x, y in points[1:-1])
        sections.append("Z")
    return " ".join(sections)


def svg_bytes(result: VectorResult) -> bytes:
    art = result.artwork
    width = result.settings.width_mm
    height = art.height_mm(width)
    root = ET.Element(f"{{{SVG_NS}}}svg", {
        "version": "1.1", "width": f"{width:g}mm", "height": f"{height:.6f}mm",
        "viewBox": f"0 0 {art.image.width} {art.image.height}",
        "fill-rule": "evenodd", "stroke": "none",
    })
    ET.SubElement(root, f"{{{SVG_NS}}}title").text = art.source_name
    ET.SubElement(root, f"{{{SVG_NS}}}desc").text = f"Mảng màu vector: {result.color_count} màu, {result.region_count} mảng. Màu RGB."
    for layer in art.layers:
        if not layer.enabled:
            continue
        group = ET.SubElement(root, f"{{{SVG_NS}}}g", {"id": layer.id, "fill": layer.color, "data-name": layer.name})
        for region in art.regions:
            if region.layer_id == layer.id:
                ET.SubElement(group, f"{{{SVG_NS}}}path", {"id": region.id, "d": _path_data(region.geometry_px)})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def write_pdf(result: VectorResult, path: str | Path, cancel: Event | None = None):
    art = result.artwork
    width_pt = result.settings.width_mm*mm
    height_pt = art.height_mm(result.settings.width_mm)*mm
    document = Canvas(str(path), pagesize=(width_pt, height_pt), pageCompression=1, invariant=1)
    document.setTitle(art.source_name)
    document.setCreator(APP_TITLE)
    document.translate(0, height_pt)
    document.scale(width_pt/art.image.width, -height_pt/art.image.height)
    for layer in art.layers:
        if not layer.enabled:
            continue
        rgb = tuple(int(layer.color[n:n+2], 16)/255 for n in (1, 3, 5))
        document.setFillColorRGB(*rgb)
        for region in art.regions:
            if region.layer_id != layer.id:
                continue
            check_cancel(cancel)
            path_object = document.beginPath()
            for ring in (region.geometry_px.exterior, *region.geometry_px.interiors):
                points = list(ring.coords)
                path_object.moveTo(*points[0])
                for point in points[1:-1]:
                    path_object.lineTo(*point)
                path_object.close()
            document.drawPath(path_object, stroke=0, fill=1, fillMode=0)
    document.showPage()
    document.save()


def render_svg_png(svg: bytes, path: str | Path, maximum=1500):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(svg)
    if not renderer.isValid():
        raise DigitizeError("Không dựng được ảnh xem trước của SVG.")
    dimensions = renderer.viewBoxF()
    factor = min(maximum/dimensions.width(), maximum/dimensions.height())
    image = QImage(max(1, round(dimensions.width()*factor)), max(1, round(dimensions.height()*factor)), QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(image.rect()))
    painter.end()
    if not image.save(str(path), "PNG"):
        raise DigitizeError("Không ghi được PNG xem trước vector.")


def vector_bundle_names(result: VectorResult):
    stem = f"{safe_name(result.artwork.source_name)}_{result.settings.width_mm:g}mm_vector"
    return [stem+".svg", stem+".pdf", stem+"_preview.png", stem+"_colors.csv", stem+"_report.json"]


def _export_vector_flat(result: VectorResult, directory: str | Path, *, overwrite=False,
                         cancel: Event | None = None, progress: Progress | None = None) -> list[Path]:
    result.settings.validate()
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    names = vector_bundle_names(result)
    targets = [destination/name for name in names]
    if not overwrite and any(path.exists() for path in targets):
        raise FileExistsError("Bộ vector đã tồn tại. Chọn thư mục khác hoặc xác nhận ghi đè.")
    with tempfile.TemporaryDirectory(prefix=".muitheu-vector-", dir=destination) as temporary:
        staging = Path(temporary)
        check_cancel(cancel)
        if progress:
            progress(15, "Đang ghi SVG và PDF vector…")
        svg = svg_bytes(result)
        (staging/names[0]).write_bytes(svg)
        write_pdf(result, staging/names[1], cancel)
        check_cancel(cancel)
        if progress:
            progress(70, "Đang ghi ảnh xem trước và bảng màu…")
        render_svg_png(svg, staging/names[2])
        with (staging/names[3]).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Thứ tự", "Tên màu", "Màu HEX", "Số mảng", "Diện tích mm²"])
            scale = result.settings.width_mm/result.artwork.image.width
            for order, layer in enumerate(result.artwork.layers, 1):
                regions = [region for region in result.artwork.regions if region.layer_id == layer.id]
                writer.writerow([order, layer.name, layer.color, len(regions), round(sum(region.geometry_px.area for region in regions)*scale*scale, 3)])
        report = {"app": APP_NAME, "version": __version__, "source": result.artwork.source_name,
                  "settings": asdict(result.settings), "width_mm": result.settings.width_mm,
                  "height_mm": result.artwork.height_mm(result.settings.width_mm), "color_space": "RGB",
                  "colors": result.color_count, "regions": result.region_count, "vertices": result.vertices,
                  "input_regions": result.input_regions, "merged_regions": result.merged_regions,
                  "raster_embedded_in_svg_pdf": False, "warnings": result.warnings,
                  "palette": [asdict(layer) for layer in result.artwork.layers]}
        (staging/names[4]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        check_cancel(cancel)
        commit_files(staging, targets, overwrite)
    if progress:
        progress(100, "Đã xuất bộ vector")
    return targets


def export_vector_bundle(result,directory,*,overwrite=False,cancel=None,progress=None,subfolder=True):
    from .export import bundle_directory
    stem=Path(vector_bundle_names(result)[0]).stem
    target=bundle_directory(directory,stem) if subfolder else Path(directory)
    existed=target.exists()
    try:return _export_vector_flat(result,target,overwrite=overwrite,cancel=cancel,progress=progress)
    except BaseException:
        if subfolder and not existed:
            try:target.rmdir()
            except OSError:pass
        raise
