from __future__ import annotations

from pathlib import Path
from threading import Event

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from shapely import coverage_is_valid, coverage_simplify

from .models import Artwork, Cancelled, DigitizeError, Layer, Region
from .coverage import coverage_polygons
from .segmentation import lab_colors, segment_colors

MAX_IMAGE_PIXELS = 24_000_000
MAX_WORKING_SIDE = 1400
MAX_REGIONS = 5000


def check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def load_artwork(source: str | Path | Image.Image, colors: int = 4,
                 cancel: Event | None = None, name: str = "Mẫu thêu", *, pdf_page: int = 0) -> Artwork:
    if not isinstance(source, Image.Image) and Path(source).suffix.lower() in (".svg", ".pdf"):
        from .vector_import import load_vector
        return load_vector(source, page=pdf_page, cancel=cancel)
    if not 1 <= colors <= 16:
        raise DigitizeError("Chọn từ 1 đến 16 màu chỉ.")
    source_path = None
    try:
        if isinstance(source, Image.Image):
            original = source.convert("RGBA")
        else:
            source_path = Path(source)
            with Image.open(source_path) as opened:
                if opened.format not in ("PNG", "JPEG", "WEBP"):
                    raise DigitizeError("Hãy chọn ảnh PNG, JPG hoặc WebP. Ưu tiên logo màu phẳng, nền trong suốt.")
                if opened.width * opened.height > MAX_IMAGE_PIXELS:
                    raise DigitizeError("Ảnh lớn hơn 24 triệu điểm ảnh. Hãy giảm kích thước ảnh trước.")
                original = ImageOps.exif_transpose(opened).convert("RGBA")
            name = source_path.stem
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise DigitizeError(f"Không đọc được ảnh: {exc}") from exc
    check_cancel(cancel)
    if original.width * original.height > MAX_IMAGE_PIXELS:
        raise DigitizeError("Ảnh lớn hơn 24 triệu điểm ảnh.")
    # Alpha is deliberately thresholded, not composited onto white.
    alpha = original.getchannel("A").point(lambda a: 255 if a >= 128 else 0)
    crop = alpha.getbbox()
    if crop is None:
        raise DigitizeError("PNG rỗng: không có điểm ảnh với độ đục từ 50% trở lên.")
    image = original.crop(crop)
    warnings = []
    if max(image.size) > MAX_WORKING_SIDE:
        image.thumbnail((MAX_WORKING_SIDE, MAX_WORKING_SIDE), Image.Resampling.LANCZOS)
        warnings.append("Ảnh lớn được thu nhỏ còn tối đa 1.400 px để tách vùng.")
    array = np.asarray(image)
    opaque = array[:, :, 3] >= 128
    labels, palette, info = segment_colors(array, colors, cancel)
    if info["error"] > 8:
        warnings.append("Ảnh có nhiều sắc thái. Đã giữ màu tối và gộp nhiễu; kiểm tra mắt, miệng, chữ trước khi thêu.")
    if info["merged"]:
        warnings.append(f"Đã gộp {info['merged']} đảo nhiễu vào mảng lân cận, giữ nền trong suốt.")
    polygons, indices = coverage_polygons(labels, cancel)
    # Simplify a shared network, never buffer each colour independently.
    # Flat artwork retains exact pixel coverage; textured edges get a small,
    # common simplification to avoid thousands of tiny staircase stitches.
    if not info["flat"]:
        simplified = coverage_simplify(polygons, tolerance=.45, simplify_boundary=False)
        if coverage_is_valid(simplified):
            polygons = simplified
    layers, regions = [], []
    used, counts = np.unique(labels[opaque], return_counts=True)
    lightness = lab_colors(palette)[:, 0]
    order = sorted(zip(used, counts), key=lambda pair: (lightness[pair[0]] < 25, -pair[1], pair[0]))
    for index, _count in order:
        check_cancel(cancel)
        rgb = palette[index]
        color = "#" + "".join(f"{int(v):02x}" for v in rgb)
        layer_id = f"color-{index}"
        layers.append(Layer(layer_id, color, f"Chỉ {len(layers) + 1:02d}"))
        for component, (geometry, label) in enumerate(zip(polygons, indices), 1):
            if label != index:
                continue
            check_cancel(cancel)
            regions.append(Region(f"{layer_id}-region-{component}", layer_id, geometry))
    return Artwork(source_path, name, image, original.size, crop, layers, regions, warnings, routing_version=2)

