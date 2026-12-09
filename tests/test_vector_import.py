from dataclasses import replace
from io import BytesIO

import numpy as np
import pytest
from PIL import Image
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from shapely import coverage_is_valid
from shapely.geometry import Point
from shapely.ops import unary_union

from muitheu.artwork import load_artwork
from muitheu.models import Cancelled, DigitizeError, Settings
from muitheu.project import load_project, save_project
from muitheu.vector_import import load_vector


def svg_file(tmp_path, body, *, width="40mm", height="30mm", viewbox="0 0 40 30"):
    path = tmp_path/"Mảng màu đã chỉnh.svg"
    path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace" '
                    f'width="{width}" height="{height}" viewBox="{viewbox}">{body}</svg>', encoding="utf-8")
    return path


def point_color(art, x_mm, y_mm):
    factor = art.image.width/art.vector_info["width_mm"]
    point = Point(x_mm*factor, y_mm*factor)
    ids = {r.layer_id for r in art.regions if r.geometry_px.covers(point)}
    return {layer.color for layer in art.layers if layer.id in ids}


def test_svg_keeps_colors_holes_paint_order_and_physical_size(tmp_path):
    path = svg_file(tmp_path, '<rect width="40" height="30" fill="#ea9b38"/>'
                   '<path d="M10 5H30V25H10Z M14 9V21H26V9Z" fill="#1a1513" fill-rule="evenodd"/>'
                   '<rect x="17" y="12" width="6" height="6" fill="#eb7194" inkstitch:angle="65"/>')
    art = load_artwork(path, colors=1)  # Raster colour limit must not requantize vectors.
    assert art.vector_info["direct_geometry"]
    assert len(art.layers) == 3 and len(art.regions) == 4
    assert art.vector_info["width_mm"] == 40 and art.height_mm(40) == 30
    assert point_color(art, 12, 15) == {"#1a1513"}
    assert point_color(art, 15, 15) == {"#ea9b38"}
    assert point_color(art, 20, 15) == {"#eb7194"}
    assert any(r.angle_deg == 65 for r in art.regions)
    shapes = [r.geometry_px for r in art.regions]
    assert coverage_is_valid(shapes)
    assert abs(sum(r.area for r in shapes)-unary_union(shapes).area) < 1e-6


@pytest.mark.parametrize("unit,value", [("mm",100),("cm",10),("in",100/25.4),("pt",100*72/25.4)])
def test_svg_units_do_not_make_a_100mm_pattern_exceed_100mm_hoop(tmp_path, unit, value):
    art = load_vector(svg_file(tmp_path, '<rect width="100" height="50" fill="#285b4b"/>',
                               width=f"{value}{unit}", height="50mm", viewbox="0 0 100 50"))
    assert abs(art.vector_info["width_mm"]-100) < .0001
    assert art.height_mm(100) == pytest.approx(50, abs=.0001)


def test_svg_curve_and_transformed_clip_are_real_geometry(tmp_path):
    path = svg_file(tmp_path, '<defs><clipPath id="cut"><rect width="10" height="10"/></clipPath></defs>'
                   '<g transform="translate(5 5)" clip-path="url(#cut)"><circle cx="5" cy="5" r="8" fill="#285b4b"/></g>')
    art = load_vector(path)
    assert art.vector_info["width_mm"] == 10 and art.height_mm(10) == 10
    assert len(art.regions) == 1
    assert art.regions[0].geometry_px.area == pytest.approx(art.image.width*art.image.height, rel=.001)


def test_svg_transparent_hole_and_opaque_white_are_distinct(tmp_path):
    path = svg_file(tmp_path, '<path fill="#285b4b" fill-rule="evenodd" d="M0 0H40V30H0Z M5 5V25H15V5Z"/>'
                   '<rect x="25" y="5" width="10" height="20" fill="white"/>')
    art = load_vector(path)
    assert point_color(art, 10, 15) == set()
    assert point_color(art, 30, 15) == {"#ffffff"}


@pytest.mark.parametrize("body", [
    '<image href="data:image/png;base64,aA==" width="20" height="20"/>',
    '<use href="https://example.com/shape.svg#x"/>',
    '<script>alert(1)</script>',
    '<defs><g id="loop"><use href="#loop"/></g></defs><use href="#loop"/>',
    '<text x="0" y="10">Tên chưa outline</text>',
    '<rect width="40" height="30" fill="red" opacity=".5"/>',
    '<defs><linearGradient id="g"/></defs><rect width="40" height="30" fill="url(#g)"/>',
])
def test_svg_unsupported_content_is_reported_instead_of_silently_lost(tmp_path, body):
    with pytest.raises(DigitizeError): load_vector(svg_file(tmp_path, body))


def test_pdf_paths_curves_clip_forms_and_page_selection(tmp_path):
    path = tmp_path/"Mảng màu.pdf"
    c = Canvas(str(path), pagesize=(40*mm,30*mm))
    c.setFillColorRGB(1,0,0); c.rect(0,0,40*mm,30*mm,stroke=0,fill=1)
    c.saveState()
    clip = c.beginPath(); clip.rect(10*mm,5*mm,20*mm,20*mm); c.clipPath(clip,stroke=0,fill=0)
    c.setFillColorRGB(0,0,1); c.circle(20*mm,15*mm,15*mm,stroke=0,fill=1)
    c.restoreState(); c.showPage()
    c.beginForm("solid",0,0,10*mm,10*mm); c.setFillColorRGB(0,1,0); c.rect(0,0,10*mm,10*mm,stroke=0,fill=1); c.endForm()
    c.saveState(); c.translate(7*mm,9*mm); c.doForm("solid"); c.restoreState(); c.save()
    first = load_artwork(path)
    assert first.vector_info["width_mm"] == 40 and first.height_mm(40) == 30
    assert point_color(first, 20, 15) == {"#0000ff"}
    assert point_color(first, 5, 15) == {"#ff0000"}
    second = load_artwork(path, pdf_page=1)
    assert second.vector_info["width_mm"] == 10 and second.height_mm(10) == 10
    assert second.vector_info["source_page"] == 2 and len(second.layers) == 1
    assert second.layers[0].color == "#00ff00"


@pytest.mark.parametrize("kind", ["text", "image", "alpha"])
def test_pdf_does_not_pretend_raster_text_or_transparency_is_flat_vector(tmp_path, kind):
    path = tmp_path/"Unsupported.pdf"; c = Canvas(str(path),pagesize=(40*mm,30*mm))
    if kind == "text": c.drawString(10,20,"Convert to outlines")
    elif kind == "alpha": c.setFillAlpha(.5); c.rect(0,0,40,30,stroke=0,fill=1)
    else:
        from reportlab.lib.utils import ImageReader
        c.drawImage(ImageReader(Image.new("RGB",(4,4),"red")),0,0,40,30)
    c.save()
    with pytest.raises(DigitizeError): load_vector(path)


def test_imported_geometry_angles_and_size_survive_project_roundtrip(tmp_path):
    art = load_vector(svg_file(tmp_path, '<rect width="40" height="30" fill="#285b4b"/>'))
    art.regions[0].angle_deg = -35
    path = tmp_path/"Vector riêng.muitheu"
    save_project(path,art,Settings(width_mm=40,colors=1),art.layers)
    restored, settings = load_project(path)
    assert restored.vector_info == art.vector_info
    assert restored.height_mm(40) == 30
    assert restored.regions[0].angle_deg == -35
    assert restored.regions[0].geometry_px.wkb == art.regions[0].geometry_px.wkb
