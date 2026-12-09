"""Optional photo/logo preparation into a shared-edge, flat-colour vector coverage."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from math import isfinite
from pathlib import Path
from threading import Event

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from shapely import coverage_is_valid, coverage_simplify

from .artwork import MAX_IMAGE_PIXELS, check_cancel
from .coverage import coverage_polygons as _coverage_polygons
from .segmentation import build_palette
from .models import Artwork, DigitizeError, Layer, Progress, Region

MAX_VECTOR_SIDE = 1000
DETAILS = {
    "simple": {"diameter": 9, "sigma": 32, "area": 0.28, "regions": 160, "tolerance": 0.10},
    "balanced": {"diameter": 5, "sigma": 20, "area": 0.10, "regions": 420, "tolerance": 0.055},
    "detailed": {"diameter": 3, "sigma": 12, "area": 0.025, "regions": 1400, "tolerance": 0.020},
}


@dataclass
class VectorSettings:
    width_mm: float = 80
    automatic_colors: bool = True
    max_colors: int = 8
    detail: str = "balanced"

    def validate(self):
        if isinstance(self.width_mm, bool) or not isinstance(self.width_mm, (int, float)) or not isfinite(self.width_mm) or not 5 <= self.width_mm <= 500:
            raise DigitizeError("Chiều rộng bản vector phải từ 5 đến 500 mm.")
        if type(self.automatic_colors) is not bool or type(self.max_colors) is not int or not 2 <= self.max_colors <= 16:
            raise DigitizeError("Giới hạn màu vector phải từ 2 đến 16.")
        if self.detail not in DETAILS:
            raise DigitizeError("Mức chi tiết vector không hợp lệ.")


@dataclass
class VectorResult:
    artwork: Artwork
    settings: VectorSettings
    color_error: float
    input_regions: int
    merged_regions: int
    vertices: int
    warnings: list[str] = field(default_factory=list)

    @property
    def color_count(self):
        return len(self.artwork.layers)

    @property
    def region_count(self):
        return len(self.artwork.regions)


def _read_source(source, name):
    path = None
    try:
        if isinstance(source, Image.Image):
            image = source.copy()
        else:
            path = Path(source)
            with Image.open(path) as opened:
                if opened.format not in ("PNG", "JPEG", "WEBP"):
                    raise DigitizeError("Chọn ảnh PNG, JPG hoặc WebP để tạo mảng màu.")
                if opened.width*opened.height > MAX_IMAGE_PIXELS:
                    raise DigitizeError("Ảnh lớn hơn 24 triệu điểm ảnh. Hãy giảm kích thước trước.")
                image = ImageOps.exif_transpose(opened).convert("RGBA")
            name = path.stem
        if image.width*image.height > MAX_IMAGE_PIXELS:
            raise DigitizeError("Ảnh lớn hơn 24 triệu điểm ảnh.")
        image = image.convert("RGBA")
        original_size = image.size
        crop = image.getchannel("A").point(lambda a: 255 if a >= 128 else 0).getbbox()
        if crop is None:
            raise DigitizeError("Ảnh rỗng: không có vùng đủ độ đục để tạo mảng màu.")
        image = image.crop(crop)
        image.thumbnail((MAX_VECTOR_SIDE, MAX_VECTOR_SIDE), Image.Resampling.LANCZOS)
        return image, original_size, crop, path, name
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise DigitizeError(f"Không đọc được ảnh: {exc}") from exc


def _lab(rgb):
    values = cv2.cvtColor(np.asarray(rgb, dtype=np.uint8).reshape(1, -1, 3), cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)
    values[:, 0] *= 100/255
    values[:, 1:] -= 128
    return values


def _quantized_palette(pixels, count):
    palette, _, _ = build_palette(pixels, count)
    distances = ((_lab(pixels)[:, None, :]-_lab(palette)[None, :, :])**2).sum(axis=2)
    error = float(np.sqrt(distances.min(axis=1)).mean())
    return palette, error


def _choose_palette(pixels, settings, cancel):
    sample = pixels[::max(1, len(pixels)//40000)]
    unique = np.unique(sample, axis=0)
    if len(unique) <= settings.max_colors:
        return unique, 0.0
    candidates = []
    sizes = range(2, settings.max_colors+1) if settings.automatic_colors else [settings.max_colors]
    for count in sizes:
        check_cancel(cancel)
        palette, error = _quantized_palette(sample, count)
        candidates.append((palette, error))
    # Smallest palette close to the best allowed palette. This retains a flat
    # logo's genuine colours and avoids spending colours on negligible shading.
    best_error = min(error for _, error in candidates)
    acceptable = best_error*1.15+0.65
    return next((palette, error) for palette, error in candidates if error <= acceptable)


def _nearest_labels(rgb, opaque, palette, cancel):
    pixels = rgb[opaque]
    palette_lab = _lab(palette)
    labels = np.full(opaque.shape, -1, dtype=np.int16)
    assignments = np.empty(len(pixels), dtype=np.int16)
    for start in range(0, len(pixels), 50000):
        check_cancel(cancel)
        lab = _lab(pixels[start:start+50000])
        distance = ((lab[:, None, :]-palette_lab[None, :, :])**2).sum(axis=2)
        assignments[start:start+len(lab)] = distance.argmin(axis=1)
    labels[opaque] = assignments
    return labels


def _count_regions(labels, colors):
    return sum(cv2.connectedComponents(np.uint8(labels == index), connectivity=4)[0]-1 for index in range(colors))


def _majority(labels, colors):
    best = np.zeros(labels.shape, dtype=np.uint8)
    chosen = labels.copy()
    for index in range(colors):
        votes = cv2.boxFilter(np.uint8(labels == index), -1, (3, 3), normalize=False,
                              borderType=cv2.BORDER_CONSTANT)
        replace = (votes >= 5) & (votes > best) & (labels >= 0)
        chosen[replace], best[replace] = index, votes[replace]
    return chosen


def _merge_small_regions(labels, palette, minimum, cancel):
    lab = _lab(palette)
    merged = 0
    height, width = labels.shape
    for index in range(len(palette)):
        check_cancel(cancel)
        count, components, stats, _ = cv2.connectedComponentsWithStats(np.uint8(labels == index), connectivity=4)
        small = np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] < minimum)+1
        for number, component in enumerate(small):
            if number % 64 == 0:
                check_cancel(cancel)
            x, y, w, h, _ = stats[component]
            x0, y0, x1, y1 = max(0, x-1), max(0, y-1), min(width, x+w+1), min(height, y+h+1)
            local = labels[y0:y1, x0:x1]
            mask = (components[y0:y1, x0:x1] == component) & (local == index)
            if not mask.any():
                continue
            ring = (cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & ~mask
            adjacent = local[ring & (local >= 0) & (local != index)]
            if not len(adjacent):
                continue  # Keep isolated opaque islands; do not erase transparency/silhouette.
            values, counts = np.unique(adjacent, return_counts=True)
            difference = np.linalg.norm(lab[values]-lab[index], axis=1)
            target = values[np.argmin(difference/(1+np.sqrt(counts)))]
            local[mask] = target
            merged += 1
    return merged


def vectorize_image(source, settings: VectorSettings | None = None, *, name="Mảng màu",
                    cancel: Event | None = None, progress: Progress | None = None) -> VectorResult:
    settings = replace(settings) if settings is not None else VectorSettings()
    settings.validate()
    check_cancel(cancel)
    if progress:
        progress(5, "Đang đọc ảnh…")
    image, original_size, crop, source_path, name = _read_source(source, name)
    array = np.asarray(image)
    opaque = array[:, :, 3] >= 128
    rgb = np.ascontiguousarray(array[:, :, :3])
    preset = DETAILS[settings.detail]
    sample = rgb[opaque][::max(1, int(opaque.sum())//40000)]
    flat = len(np.unique(sample, axis=0)) <= settings.max_colors
    filtered = rgb if flat else cv2.bilateralFilter(rgb, preset["diameter"], preset["sigma"], preset["diameter"])
    if progress:
        progress(18, "Đang cân bằng số màu…")
    palette, error = _choose_palette(filtered[opaque], settings, cancel)
    labels = _nearest_labels(filtered, opaque, palette, cancel)
    initial_regions = _count_regions(labels, len(palette))
    if not flat and settings.detail != "detailed":
        labels = _majority(labels, len(palette))
        if settings.detail == "simple":
            labels = _majority(labels, len(palette))
    if progress:
        progress(40, "Đang gộp mảng nhỏ, giữ vùng trong suốt…")
    scale = settings.width_mm/image.width
    minimum = max(2, preset["area"]/(scale*scale))
    merged = 0
    for attempt in range(5):
        check_cancel(cancel)
        merged += _merge_small_regions(labels, palette, minimum, cancel)
        count = _count_regions(labels, len(palette))
        if count <= preset["regions"]:
            break
        minimum *= 1.8
    if progress:
        progress(65, "Đang dựng biên vector chung…")
    polygons, indices = _coverage_polygons(labels, cancel)
    tolerance = min(2.5, preset["tolerance"]/scale)
    if scale <= 0.25:
        # Sub-pixel tolerances below a grid triangle's area leave a staircase.
        # Smooth normal-resolution artwork, while keeping genuinely coarse art exact.
        tolerance = max(tolerance, {"simple": 1.2, "balanced": 0.8, "detailed": 0.35}[settings.detail])
    simplified = coverage_simplify(polygons, tolerance=tolerance, simplify_boundary=True)
    check_cancel(cancel)
    if not coverage_is_valid(simplified):
        raise DigitizeError("Không làm gọn được biên mảng màu an toàn. Hãy chọn mức Giữ chi tiết.")
    used = sorted(set(indices), key=lambda index: -int((labels == index).sum()))
    layer_map, layers = {}, []
    for index in used:
        color = "#"+"".join(f"{int(value):02x}" for value in palette[index])
        layer = Layer(f"vector-color-{index}", color, f"Màu {len(layers)+1:02d}")
        layers.append(layer)
        layer_map[index] = layer.id
    regions, vertices = [], 0
    for number, (shape, index) in enumerate(zip(simplified, indices), 1):
        if shape.is_empty or not shape.is_valid:
            raise DigitizeError("Có mảng vector bị rỗng sau khi làm gọn.")
        vertices += len(shape.exterior.coords)+sum(len(ring.coords) for ring in shape.interiors)
        regions.append(Region(f"vector-region-{number}", layer_map[index], shape))
    if vertices > 300000:
        raise DigitizeError("Vector còn quá nhiều điểm. Chọn Ít mảng hoặc giảm giới hạn màu.")
    warnings = []
    if len(regions) > preset["regions"]:
        warnings.append(f"Còn {len(regions)} mảng do ảnh có nhiều đảo rời. Các đảo trong suốt được giữ để không mất hình.")
    if error > 13:
        warnings.append("Ảnh có nhiều sắc thái; xem lại các chi tiết quan trọng hoặc tăng giới hạn màu.")
    info = {"settings": asdict(settings), "colors": len(layers), "regions": len(regions),
            "vertices": vertices, "source_regions": initial_regions, "merged_regions": merged}
    artwork = Artwork(source_path, name, image, original_size, crop, layers, regions, warnings, info, routing_version=2)
    if progress:
        progress(100, "Đã tạo mảng màu vector")
    return VectorResult(artwork, settings, error, initial_regions, merged, vertices, warnings)
