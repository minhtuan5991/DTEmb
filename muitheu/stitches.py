from __future__ import annotations

from copy import deepcopy
from math import ceil, cos, hypot, radians, sin
from threading import Event

from shapely import affinity
from shapely.geometry import LineString, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.prepared import prep

from .artwork import check_cancel
from .models import Artwork, Command, DigitizeError, Layer, Progress, Settings, StitchPlan

MAX_STITCHES = 700_000


def _segments(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "LineString":
        coords = list(geometry.coords)
        if len(coords) >= 2 and geometry.length >= 0.1:
            return [(coords[0][0], coords[-1][0])]
        return []
    if hasattr(geometry, "geoms"):
        return [s for part in geometry.geoms for s in _segments(part)]
    return []


def _row_tracks(shape: BaseGeometry, spacing: float, cancel: Event | None):
    """Match overlapping intervals in adjacent rows to avoid jumping over a hole on every row."""
    x0, y0, x1, y1 = shape.bounds
    count = max(1, ceil((y1 - y0) / spacing))
    tracks = []
    active = []
    for row in range(count):
        check_cancel(cancel)
        y = y0 + min(spacing / 2, (y1 - y0) / 2) + row * spacing
        if y > y1:
            break
        spans = sorted((min(a, b), max(a, b), y) for a, b in _segments(
            shape.intersection(LineString([(x0 - 1, y), (x1 + 1, y)]))))
        matches = []
        for j, span in enumerate(spans):
            for track_index in active:
                previous = tracks[track_index][-1]
                overlap = min(span[1], previous[1]) - max(span[0], previous[0])
                if overlap >= -0.01:
                    matches.append((overlap, j, track_index))
        assigned, used, next_active = set(), set(), []
        for _, j, track_index in sorted(matches, reverse=True):
            if j not in assigned and track_index not in used:
                tracks[track_index].append(spans[j])
                assigned.add(j)
                used.add(track_index)
                next_active.append(track_index)
        for j, span in enumerate(spans):
            if j not in assigned:
                tracks.append([span])
                next_active.append(len(tracks) - 1)
        active = next_active
    return tracks


def generate_plan(artwork: Artwork, settings: Settings, *, layers: list[Layer] | None = None,
                  cancel: Event | None = None, progress: Progress | None = None) -> StitchPlan:
    settings = deepcopy(settings)
    settings.validate()
    selected = deepcopy(layers if layers is not None else artwork.layers)
    if not selected or not any(l.enabled for l in selected):
        raise DigitizeError("Bật ít nhất một lớp màu để tạo mũi.")
    height = artwork.height_mm(settings.width_mm)
    if settings.width_mm > settings.hoop_width_mm + 1e-6 or height > settings.hoop_height_mm + 1e-6:
        raise DigitizeError(f"Mẫu {settings.width_mm:g} × {height:.1f} mm vượt khung "
                            f"{settings.hoop_width_mm:g} × {settings.hoop_height_mm:g} mm. "
                            "Giảm chiều rộng hoặc chọn khung lớn hơn.")
    scale = settings.width_mm / artwork.image.width
    commands: list[Command] = []
    warnings = list(artwork.warnings)
    skipped = 0
    narrow = 0
    used_layers = []
    position = (0.0, 0.0)
    last_region = ""
    total_regions = max(1, len(artwork.regions))
    processed = 0

    def emit(x, y, kind, layer_id, region_id, phase="fill"):
        nonlocal position
        check_cancel(cancel)
        if len(commands) >= MAX_STITCHES:
            raise DigitizeError("Mẫu vượt 700.000 lệnh. Hãy tăng khoảng hàng hoặc giảm kích thước.")
        # All consumers use exactly the same 0.1 mm coordinates as machine files.
        x, y = round(float(x), 1), round(float(y), 1)
        if kind == "stitch" and commands and commands[-1].kind == "stitch" and (x, y) == position:
            return
        commands.append(Command(x, y, kind, layer_id, region_id, phase))
        position = (x, y)

    def travel(point, layer_id, region_id, phase):
        if settings.trim_jumps and commands and hypot(point[0] - position[0], point[1] - position[1]) >= 3:
            emit(*position, "trim", layer_id, region_id, phase)
        emit(*point, "jump", layer_id, region_id, phase)
        emit(*point, "stitch", layer_id, region_id, phase)

    def stitch_path(point):
        start = position
        distance = hypot(point[0] - start[0], point[1] - start[1])
        # Leave 0.15 mm rounding tolerance below the configured maximum.
        parts = max(1, ceil(distance / max(0.2, settings.stitch_length_mm - 0.15)))
        return [(round(start[0] + (point[0] - start[0]) * n / parts, 1),
                 round(start[1] + (point[1] - start[1]) * n / parts, 1))
                for n in range(1, parts + 1)]

    def sew_to(point, layer_id, region_id, phase):
        for step in stitch_path(point):
            emit(*step, "stitch", layer_id, region_id, phase)

    def fill(shape, angle, spacing, layer_id, region_id, phase):
        nonlocal last_region
        rotated = affinity.rotate(shape, angle, origin=(0, 0))
        tracks = _row_tracks(rotated, spacing, cancel)
        theta = radians(-angle)
        co, si = cos(theta), sin(theta)

        def transform(x, y):
            return (x * co - y * si, x * si + y * co)

        # New imports check the *final rounded polyline*, inside the maximum
        # 0.1 mm coordinate-rounding envelope. Checking unrounded connectors
        # rejected nearly every boundary row when its last needle rounded out.
        # Old projects keep the original routing until explicitly resegmented.
        improved_routing = artwork.routing_version >= 2
        inside = shape.buffer(.075 if improved_routing else .001)
        if improved_routing:
            inside = prep(inside)
        for track in tracks:
            check_cancel(cancel)
            for row, (left, right, y) in enumerate(track):
                a, b = transform(left, y), transform(right, y)
                if row % 2:
                    a, b = b, a
                rounded_a = (round(a[0], 1), round(a[1], 1))
                connect = commands and last_region == region_id and commands[-1].kind == "stitch"
                if connect:
                    limit = (max(.6, min(1.2, spacing*2.5)) if settings.connector_policy == "short" and phase == "fill"
                             else settings.stitch_length_mm * 2)
                    connect = hypot(a[0] - position[0], a[1] - position[1]) <= limit
                if connect:
                    path = [position, *stitch_path(rounded_a)] if improved_routing else [position, rounded_a]
                    connect = inside.covers(LineString(path))
                if connect:
                    sew_to(rounded_a, layer_id, region_id, phase)
                else:
                    if (settings.connector_policy == "short" and phase == "fill" and commands
                            and last_region == region_id and hypot(a[0]-position[0], a[1]-position[1]) > 1.2):
                        # A jump still leaves a floating thread unless the machine
                        # trims it. Do not merely hide a rejected diagonal in preview.
                        emit(*position, "trim", layer_id, region_id, phase)
                    travel(a, layer_id, region_id, phase)
                    if settings.lock_stitches:
                        length = hypot(b[0] - a[0], b[1] - a[1])
                        fraction = min(0.6, length / 3) / max(length, 1e-8)
                        tack = (a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction)
                        sew_to(tack, layer_id, region_id, phase)
                        sew_to(a, layer_id, region_id, phase)
                # Stagger needle positions in a four-row cycle.
                length = hypot(b[0] - a[0], b[1] - a[1])
                direction = ((b[0] - a[0]) / max(length, 1e-8), (b[1] - a[1]) / max(length, 1e-8))
                step = settings.stitch_length_mm - 0.15
                distance = step * (0.25 + (row % 4) * 0.25)
                while distance < length - 0.15:
                    sew_to((a[0] + direction[0] * distance, a[1] + direction[1] * distance), layer_id, region_id, phase)
                    distance += step
                sew_to(b, layer_id, region_id, phase)
                last_region = region_id
            if settings.lock_stitches and track:
                # Backtrack on the last sewn segment; never create an arbitrary cross-hole tie.
                prior = next((c for c in reversed(commands[:-1]) if c.kind == "stitch" and (c.x, c.y) != position), None)
                if prior is not None:
                    end = position
                    distance = hypot(prior.x - end[0], prior.y - end[1])
                    fraction = min(0.6, distance / 2) / max(distance, 1e-8)
                    tack = (end[0] + (prior.x - end[0]) * fraction, end[1] + (prior.y - end[1]) * fraction)
                    sew_to(tack, layer_id, region_id, phase)
                    sew_to(end, layer_id, region_id, phase)

    for layer in selected:
        if not layer.enabled:
            continue
        if layer.angle_deg is not None and (not isinstance(layer.angle_deg, (float, int)) or not -180 <= layer.angle_deg <= 180):
            raise DigitizeError("Góc riêng của lớp không hợp lệ.")
        shapes = []
        for region in artwork.regions:
            if region.layer_id != layer.id:
                continue
            processed += 1
            check_cancel(cancel)
            shape = affinity.scale(region.geometry_px, scale, scale, origin=(0, 0))
            shape = affinity.translate(shape, -settings.width_mm / 2, -height / 2)
            if settings.pull_compensation_mm:
                shape = shape.buffer(settings.pull_compensation_mm, join_style=2)
            if shape.area < settings.min_area_mm2:
                skipped += 1
                continue
            if min(shape.bounds[2] - shape.bounds[0], shape.bounds[3] - shape.bounds[1]) < 0.7:
                narrow += 1
            shapes.append((region.id, shape, region.angle_deg))
        if not shapes:
            continue
        # Check that this layer has fillable rows before introducing a colour block.
        start_index = len(commands)
        if used_layers:
            emit(*position, "color", layer.id, "")
        angle = layer.angle_deg if layer.angle_deg is not None else settings.angle_deg
        for region_id, shape, region_angle in shapes:
            effective_angle = region_angle if region_angle is not None else angle
            if progress:
                progress(min(88, 25 + int(processed / total_regions * 60)), f"Đang tạo mũi · {layer.name}")
            if settings.underlay:
                inset = shape.buffer(-0.25)
                if not inset.is_empty:
                    fill(inset, effective_angle + 90, max(1.2, settings.row_spacing_mm * 3), layer.id, region_id, "underlay")
            fill(shape, effective_angle, settings.row_spacing_mm, layer.id, region_id, "fill")
        if any(c.kind == "stitch" for c in commands[start_index:]):
            used_layers.append(layer)
        else:
            del commands[start_index:]
    if not used_layers:
        raise DigitizeError("Không còn vùng có thể thêu. Hãy giảm ngưỡng lọc vùng hoặc tăng kích thước.")
    if settings.pull_compensation_mm and any(c.kind == "stitch" and
            (abs(c.x) > settings.hoop_width_mm/2+.1 or abs(c.y) > settings.hoop_height_mm/2+.1) for c in commands):
        raise DigitizeError("Mũi sau bù co vượt khung thêu. Hãy chọn khung lớn hơn.")
    if skipped:
        warnings.append(f"Đã bỏ {skipped} vùng nhỏ hơn {settings.min_area_mm2:g} mm² ở kích thước này.")
    if narrow:
        warnings.append(f"Có {narrow} vùng mảnh dưới 0,7 mm. Kiểm tra độ đọc được của chữ khi thêu thử.")
    if settings.trim_jumps:
        warnings.append("Lệnh cắt DST phụ thuộc cách máy nhận chuỗi nhảy; kiểm tra hồ sơ máy trước khi sản xuất.")
    emit(*position, "end", used_layers[-1].id, "")
    if progress:
        progress(90, "Đang dựng ảnh mô phỏng…")
    return StitchPlan(artwork, settings, commands, used_layers, warnings, skipped)
