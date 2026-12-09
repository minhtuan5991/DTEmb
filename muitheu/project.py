from __future__ import annotations

import base64
import binascii
import json
import os
import re
import tempfile
from dataclasses import asdict
from io import BytesIO
from pathlib import Path

from PIL import Image
from shapely import from_wkb

from .models import Artwork, DigitizeError, Layer, Region, RegionStyle, Settings
from .preview import png_bytes


def save_project(path: str | Path, artwork: Artwork, settings: Settings, layers: list[Layer]) -> None:
    settings.validate()
    for region in artwork.regions:
        region.validate()
    stored_settings=settings.to_dict()
    schema=4 if settings.seam_overlap_mm else 3
    if not settings.seam_overlap_mm:stored_settings.pop('seam_overlap_mm')
    data = {
        "format": "muitheu", "version": schema,
        "image_png": base64.b64encode(png_bytes(artwork.image)).decode("ascii"),
        "source_name": artwork.source_name, "original_size": artwork.original_size, "crop_box": artwork.crop_box,
        "settings": stored_settings, "layers": [asdict(layer) for layer in layers],
        "regions": [{"id": r.id, "layer_id": r.layer_id, "wkb": r.geometry_px.wkb_hex,
                     "stitch_type": r.stitch_type, "angle_deg": r.angle_deg, "style": asdict(r.style),
                     "entry_px":r.entry_px,"exit_px":r.exit_px,"satin_rails":r.satin_rails,
                     "satin_rungs":r.satin_rungs,"curves":r.curves,"run_paths":r.run_paths,
                     "satin_paths":r.satin_paths,"font_underlay":r.font_underlay} for r in artwork.regions],
        "warnings": artwork.warnings,
        "vector_info": artwork.vector_info,
        "routing_version": artwork.routing_version,
        "geometry_edited":artwork.geometry_edited,
        "design_info":artwork.design_info,
    }
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".muitheu-", suffix=".tmp", dir=destination.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
        os.replace(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)


def load_project(path: str | Path) -> tuple[Artwork, Settings]:
    try:
        if Path(path).stat().st_size > 40_000_000:
            raise DigitizeError("Dự án lớn hơn giới hạn 40 MB.")
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("format") != "muitheu" or data.get("version") not in (1,2,3,4):
            raise DigitizeError("Định dạng hoặc phiên bản dự án chưa được hỗ trợ.")
        settings = Settings(**data["settings"])
        settings.validate()
        raw_image = base64.b64decode(data["image_png"], validate=True)
        with Image.open(BytesIO(raw_image)) as opened:
            if max(opened.size) > 1400:
                raise DigitizeError("Ảnh trong dự án vượt giới hạn 1.400 px.")
            image = opened.convert("RGBA")
        layers = [Layer(**item) for item in data["layers"]]
        ids = {layer.id for layer in layers}
        if not 1 <= len(layers) <= 16 or len(ids) != len(layers):
            raise DigitizeError("Danh sách lớp trong dự án không hợp lệ.")
        for layer in layers:
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", layer.color) or not isinstance(layer.enabled, bool):
                raise DigitizeError("Màu chỉ trong dự án không hợp lệ.")
            if not all(isinstance(v, str) and len(v) <= 200 for v in (layer.id, layer.name, layer.code)):
                raise DigitizeError("Thông tin chỉ trong dự án không hợp lệ.")
        regions = [Region(item["id"], item["layer_id"], from_wkb(item["wkb"]),
                          item.get("stitch_type", "inherit"), item.get("angle_deg"),
                          RegionStyle(**item.get("style",{})),item.get("entry_px"),item.get("exit_px"),
                          item.get("satin_rails"),item.get("satin_rungs",[]),item.get("curves"),item.get("run_paths"),
                          item.get('satin_paths'),item.get('font_underlay',{})) for item in data["regions"]]
        if not 1 <= len(regions) <= 5000 or len({r.id for r in regions}) != len(regions):
            raise DigitizeError("Danh sách vùng trong dự án không hợp lệ.")
        for region in regions:
            region.validate()
            if region.layer_id not in ids or region.geometry_px.is_empty or not region.geometry_px.is_valid:
                raise DigitizeError("Hình học vùng trong dự án không hợp lệ.")
            bounds = region.geometry_px.bounds
            if not all(-2 <= value <= 1402 for value in bounds):
                raise DigitizeError("Tọa độ vùng trong dự án nằm ngoài giới hạn ảnh.")
        warnings = data.get("warnings", [])
        if not isinstance(warnings, list) or not all(isinstance(item, str) for item in warnings):
            raise DigitizeError("Ghi chú dự án không hợp lệ.")
        vector_info = data.get("vector_info", {})
        if not isinstance(vector_info, dict):
            raise DigitizeError("Thông tin mảng màu trong dự án không hợp lệ.")
        design_info=data.get('design_info',{})
        if not isinstance(design_info,dict) or len(json.dumps(design_info,ensure_ascii=False))>2_000_000:
            raise DigitizeError('Thông tin chữ/phối màu của dự án không hợp lệ.')
        if 'fabric_color' in design_info and not re.fullmatch(r'#[0-9a-fA-F]{6}',str(design_info['fabric_color'])):
            raise DigitizeError('Màu vải của dự án không hợp lệ.')
        routing_version = data.get("routing_version", 1)
        if type(routing_version) is not int or routing_version not in (1, 2):
            raise DigitizeError("Phiên bản lập đường mũi chưa được hỗ trợ.")
        artwork = Artwork(None, str(data["source_name"])[:200], image,
                          tuple(data["original_size"]), tuple(data["crop_box"]), layers, regions, warnings, vector_info, routing_version,
                          bool(data.get("geometry_edited",False)),design_info)
        return artwork, settings
    except DigitizeError:
        raise
    except Exception as exc:
        raise DigitizeError(f"Không mở được dự án: {exc}") from exc

