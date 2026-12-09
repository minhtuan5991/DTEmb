"""Local ZigZag adapter. Only our closed geometry is sent to the process.

No raster tracing, network, automatic installation or fallback is involved.
The decoded PES needle stream (including the engine's locks) is canonical;
the app normalizes long stitches and applies its explicit jump/trim policy.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from math import ceil, floor, hypot, isfinite
import os
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Event
import time
from xml.etree import ElementTree as ET

import pyembroidery as emb
from shapely import affinity
from shapely.geometry import LineString
from shapely.prepared import prep

from .artwork import check_cancel
from .models import Artwork, Command, DigitizeError, Layer, Progress, Settings, StitchPlan

ENGINE_VERSION = "0.1.18"
EXPECTED_SHA256 = "ea61958aadcb8e56ee75616ee5dd2570484e0a8010c030afd1683d41692140bb"
MAX_COMMANDS = 700_000
MAX_FILE_BYTES = 40_000_000
PROCESS_TIMEOUT = 90.0
SVG_NS = "http://www.w3.org/2000/svg"


def binary_path() -> Path:
    return Path(__file__).resolve().parent / "vendor" / "zigzag" / "zigzag-cli.exe"


def _polygons(shape):
    if shape.geom_type == "Polygon":
        return [shape]
    if shape.geom_type == "MultiPolygon":
        return list(shape.geoms)
    raise DigitizeError("ZigZag cần vùng Polygon hoặc MultiPolygon hợp lệ.")


def _path_data(shape) -> str:
    parts = []
    for poly in _polygons(shape):
        for ring in (poly.exterior, *poly.interiors):
            points = list(ring.coords)
            parts.append(f"M{points[0][0]:.6f},{points[0][1]:.6f}")
            parts.extend(f"L{x:.6f},{y:.6f}" for x, y in points[1:-1])
            parts.append("Z")
    return " ".join(parts)


def _auto_type(shape) -> str:
    """Conservative strip heuristic, not semantic recognition of lettering."""
    if shape.geom_type != "Polygon" or shape.interiors:
        return "tatami"
    rect = shape.minimum_rotated_rectangle
    coords = list(rect.exterior.coords)
    sides = [hypot(coords[i+1][0]-coords[i][0], coords[i+1][1]-coords[i][1]) for i in (0, 1)]
    narrow, long = sorted(sides)
    if (1.2 <= narrow <= 6 and long >= narrow * 3 and shape.area / max(rect.area, 1e-9) >= 0.7
            and shape.buffer(-narrow * 0.2).geom_type == "Polygon"):
        return "satin"
    return "tatami"


def _svg_input(artwork: Artwork, settings: Settings, layers: list[Layer], cancel: Event | None):
    height = artwork.height_mm(settings.width_mm)
    scale = settings.width_mm / artwork.image.width
    root = ET.Element("svg", {"xmlns": SVG_NS, "width": f"{settings.width_mm:.9f}mm",
                             "height": f"{height:.9f}mm",
                             "viewBox": f"0 0 {settings.width_mm:.9f} {height:.9f}",
                             "fill-rule": "evenodd"})
    objects, modes, skipped, shapes = {}, {}, 0, []
    layer_ids = {layer.id for layer in layers}
    if len(layer_ids) != len(layers):
        raise DigitizeError("ID các lớp màu phải khác nhau.")
    for layer in layers:
        if not layer.enabled:
            continue
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", layer.color):
            raise DigitizeError("Màu chỉ không hợp lệ.")
        layer_angle = layer.angle_deg if layer.angle_deg is not None else settings.angle_deg
        if isinstance(layer_angle, bool) or not isinstance(layer_angle, (int, float)) or not isfinite(layer_angle) or not -180 <= layer_angle <= 180:
            raise DigitizeError("Góc riêng của lớp không hợp lệ.")
        for region in artwork.regions:
            check_cancel(cancel)
            if region.layer_id != layer.id:
                continue
            region.validate()
            angle = region.angle_deg if region.angle_deg is not None else layer_angle
            shape = affinity.scale(region.geometry_px, scale, scale, origin=(0, 0))
            if shape.is_empty or not shape.is_valid:
                raise DigitizeError("Hình học vùng không hợp lệ.")
            _polygons(shape)
            if shape.area < settings.min_area_mm2:
                skipped += 1
                continue
            mode = settings.stitch_mode if region.stitch_type == "inherit" else region.stitch_type
            mode = _auto_type(shape) if mode == "auto" else mode
            kind = "fill" if mode == "tatami" else mode
            spacing = settings.satin_spacing_mm if mode == "satin" else settings.row_spacing_mm
            # Native positive angles turn counterclockwise on our y-down canvas.
            satin_limit = settings.satin_max_length_mm if mode == "satin" else settings.stitch_length_mm
            token = (f"r{len(objects)}_{kind}_a={-angle:g}_s={spacing:g}_l={settings.stitch_length_mm:g}"
                     f"_u={int(settings.underlay)}_pc={settings.pull_compensation_mm:g}"
                     f"_split={satin_limit:g}_o={len(objects)}_keep=1")
            attrs = {"id": token, "d": _path_data(shape), "fill-rule": "evenodd"}
            if mode == "run":
                # Run follows every closed outer/inner boundary, not a centerline.
                attrs.update({"fill": "none", "stroke": layer.color, "stroke-width": "0.01"})
            else:
                attrs.update({"fill": layer.color, "stroke": "none"})
            ET.SubElement(root, "path", attrs)
            objects[token] = (region.id, layer.id)
            modes[region.id] = mode
            shapes.append(shape)
    if not objects:
        raise DigitizeError("Không còn vùng có thể thêu. Hãy giảm ngưỡng lọc vùng hoặc bật một lớp màu.")
    # ZigZag Document::from_svg centers the input geometry bounds (not needle
    # bounds), rounded in 0.1mm. Restore that known source offset after decoding.
    x0, y0 = min(s.bounds[0] for s in shapes), min(s.bounds[1] for s in shapes)
    x1, y1 = max(s.bounds[2] for s in shapes), max(s.bounds[3] for s in shapes)
    center = (floor((x0+x1)*5 + 0.5)/10, floor((y0+y1)*5 + 0.5)/10)
    translation = (center[0]-settings.width_mm/2, center[1]-height/2)
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if len(data) > MAX_FILE_BYTES:
        raise DigitizeError("Hình học SVG vượt giới hạn 40 MB. Hãy giảm chi tiết.")
    return data, objects, modes, translation, skipped


def _read_limited(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise DigitizeError("Đầu ra ZigZag thiếu hoặc vượt giới hạn 40 MB.")
    return path.read_bytes()


def _run_cli(args: list[str], folder: Path, cancel: Event | None, timeout: float = PROCESS_TIMEOUT,
             outputs: tuple[Path, ...] = ()) -> str:
    check_cancel(cancel)
    stdout, stderr = folder / "stdout.log", folder / "stderr.log"
    process = None
    try:
        with stdout.open("wb") as out, stderr.open("wb") as err:
            process = subprocess.Popen(args, stdout=out, stderr=err, cwd=folder,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            started = time.monotonic()
            while process.poll() is None:
                check_cancel(cancel)
                if time.monotonic() - started > timeout:
                    raise DigitizeError("ZigZag tính quá thời gian cho phép. Hãy giảm chi tiết hoặc kích thước.")
                if any(p.exists() and p.stat().st_size > MAX_FILE_BYTES for p in (*outputs, stdout, stderr)):
                    raise DigitizeError("Đầu ra ZigZag vượt giới hạn 40 MB.")
                if cancel is None:
                    time.sleep(0.05)
                else:
                    cancel.wait(0.05)
        check_cancel(cancel)
        if process.returncode:
            message = _read_limited(stderr).decode("utf-8", errors="replace").strip()[-1500:]
            raise DigitizeError(f"ZigZag không tạo được mũi: {message or 'Tiến trình kết thúc với lỗi.'}")
        return _read_limited(stdout).decode("utf-8", errors="replace")
    except OSError as exc:
        raise DigitizeError(f"Không chạy được bộ ZigZag: {exc}") from exc
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def _decode(pes: Path, sidecar: Path, objects: dict, translation: tuple[float, float], cancel: Event | None):
    _read_limited(pes)
    mapping = json.loads(_read_limited(sidecar).decode("utf-8"))
    pattern = emb.read(str(pes))
    raw = pattern.stitches
    if not raw or len(raw) > MAX_COMMANDS:
        raise DigitizeError("ZigZag trả về mẫu rỗng hoặc vượt 700.000 lệnh.")
    if (raw[0][2] & emb.COMMAND_MASK) != emb.JUMP or (raw[-1][2] & emb.COMMAND_MASK) != emb.END:
        raise DigitizeError("Luồng PES ZigZag không đúng phiên bản đã kiểm chứng.")
    needle_count = sum(s[2] & emb.COMMAND_MASK == emb.STITCH for s in raw)
    if not needle_count or needle_count > MAX_COMMANDS:
        raise DigitizeError("Không còn mũi có thể thêu từ vùng đã chọn.")
    # The PEC box-offset words decode as an initial JUMP. This is a file
    # placement offset, not a needle-bbox fit or a user scale operation.
    box_offset = (raw[0][0]/10, raw[0][1]/10)
    end_range = mapping["ranges"][-1]
    end_at = end_range["at_mm"]
    if (end_range["object"] is not None or end_range["first_stitch"] is not None
            or any(abs(raw[-1][axis]/10-box_offset[axis]-end_at[axis]) > 0.051 for axis in (0, 1))):
        raise DigitizeError("Không đối chiếu được gốc tọa độ PES với bản đồ vùng ZigZag.")
    by_index = {}
    declared_count = 0
    for item in mapping["objects"]:
        key = item["id"]
        if key not in objects:
            raise DigitizeError("ZigZag trả về ID vùng ngoài thiết kế.")
        by_index[item["index"]] = objects[key]
        declared_count += item["stitches"]
    if declared_count != needle_count:
        raise DigitizeError("Số mũi PES không khớp bản đồ vùng ZigZag.")
    owners = [None] * needle_count
    for entry in mapping["ranges"]:
        check_cancel(cancel)
        first, last = entry["first_stitch"], entry["last_stitch"]
        if first is None:
            continue
        if type(first) is not int or type(last) is not int or not 0 <= first <= last < needle_count:
            raise DigitizeError("Bản đồ thứ tự mũi ZigZag không hợp lệ.")
        owner = by_index.get(entry["object"])
        if owner is None or any(owners[i] is not None for i in range(first, last+1)):
            raise DigitizeError("Bản đồ vùng ZigZag bị thiếu hoặc chồng lặp.")
        owners[first:last+1] = [owner] * (last-first+1)
    if any(owner is None for owner in owners):
        raise DigitizeError("Có mũi PES không gắn với vùng nguồn.")
    moves, needle_index = [], 0
    for index, (x, y, flag) in enumerate(raw):
        if index % 1000 == 0:
            check_cancel(cancel)
        op = flag & emb.COMMAND_MASK
        if op in (emb.TRIM, emb.COLOR_CHANGE):
            # PEC marks long jumps as trims. Apply our actual 3mm policy after
            # decoding instead of treating these decoder flags as machine intent.
            continue
        if index == 0:
            continue  # placement header, verified against sidecar above
        if op not in (emb.STITCH, emb.JUMP, emb.END):
            raise DigitizeError("ZigZag trả về lệnh PES chưa được hỗ trợ.")
        owner = owners[min(needle_index, needle_count-1)]
        if op == emb.STITCH:
            needle_index += 1
        xx = round(x/10-box_offset[0]+translation[0], 1)
        yy = round(y/10-box_offset[1]+translation[1], 1)
        if not isfinite(xx) or not isfinite(yy) or max(abs(xx), abs(yy)) > 1000:
            raise DigitizeError("Tọa độ ZigZag nằm ngoài giới hạn.")
        kind = {emb.STITCH: "stitch", emb.JUMP: "jump", emb.END: "end"}[op]
        moves.append(Command(xx, yy, kind, owner[1], owner[0]))
    return moves


def _guard_sewn_paths(moves, artwork, settings, modes, cancel, *, force_trim=False, boundary_tolerance=0):
    """Never sew a flattened/rounded connector across an uncovered gap.

    SVG flattening and 0.1 mm machine coordinates can shortcut a concave pixel
    boundary even when both needle endpoints are inside it. Jump first, then
    keep the needle point; the normalizer applies the user's trim policy.
    Compensation is deliberately allowed outside the original shape.
    """
    scale = settings.width_mm / artwork.image.width
    height = artwork.height_mm(settings.width_mm)
    allowed = {}
    direct_fonts={r.id for r in artwork.regions if r.satin_paths}
    for region in artwork.regions:
        if region.id not in modes:
            continue
        check_cancel(cancel)
        shape = affinity.translate(affinity.scale(region.geometry_px, scale, scale, origin=(0, 0)),
                                   -settings.width_mm/2, -height/2)
        compensation = settings.pull_compensation_mm if modes[region.id] != "run" else 0
        # 0.1 mm encoding plus the pinned SVG flattener's 0.03 mm tolerance.
        shape = shape.buffer(0.12 + boundary_tolerance + compensation)
        allowed[region.id] = (shape, prep(shape))
    previous = (0.0, 0.0)
    result, guarded = [], 0
    for index, command in enumerate(moves):
        if index % 500 == 0:
            check_cancel(cancel)
        point = (command.x, command.y)
        if command.kind == "stitch" and previous != point and command.region_id not in direct_fonts:
            shape, prepared = allowed[command.region_id]
            line = LineString([previous, point])
            if not prepared.covers(line) and line.difference(shape).length > 0.01:
                if force_trim:
                    result.append(Command(*previous, "trim", command.layer_id, command.region_id))
                result.append(Command(*point, "jump", command.layer_id, command.region_id))
                guarded += 1
        if len(result) >= MAX_COMMANDS:
            raise DigitizeError("Mẫu vượt 700.000 lệnh. Hãy giảm kích thước hoặc mật độ.")
        result.append(command)
        previous = point
    return result, guarded


def _normalize(moves: list[Command], settings: Settings, layers: list[Layer], modes: dict, cancel: Event | None, *, region_settings=None):
    commands, used, split_count = [], [], 0
    by_id = {layer.id: layer for layer in layers}
    position = (0.0, 0.0)
    current_layer = None
    active_layers = {move.layer_id for move in moves if move.kind == "stitch"}

    def emit(command):
        nonlocal position
        if len(commands) >= MAX_COMMANDS:
            raise DigitizeError("Mẫu vượt 700.000 lệnh. Hãy giảm kích thước hoặc mật độ.")
        commands.append(command)
        position = (command.x, command.y)

    for index, move in enumerate(moves):
        if index % 500 == 0:
            check_cancel(cancel)
        config=(region_settings or {}).get(move.region_id,settings)
        if move.kind != "end" and move.layer_id not in active_layers:
            continue
        if move.kind != "end" and move.layer_id != current_layer:
            if current_layer is not None:
                emit(Command(*position, "color", move.layer_id))
            current_layer = move.layer_id
            used.append(deepcopy(by_id[current_layer]))
        if move.kind == "jump":
            starts_group = index == 0 or moves[index-1].kind != "jump" or moves[index-1].layer_id != move.layer_id
            if starts_group and config.trim_jumps and any(c.kind == "stitch" for c in commands[-2:]):
                tail = index
                while tail+1 < len(moves) and moves[tail+1].kind == "jump" and moves[tail+1].layer_id == move.layer_id:
                    tail += 1
                distance = hypot(moves[tail].x-position[0], moves[tail].y-position[1])
                if distance >= 3:
                    emit(Command(*position, "trim", move.layer_id, move.region_id))
        if move.kind == "stitch":
            start = position
            distance = hypot(move.x-start[0], move.y-start[1])
            limit = config.satin_max_length_mm if modes[move.region_id] == "satin" else config.stitch_length_mm
            if move.phase in ("underlay","travel"):limit=min(2,limit)
            parts = 1 if distance <= limit+1e-6 else ceil(distance/max(0.2, limit-0.15))
            split_count += parts-1
            for part in range(1, parts+1):
                x = round(start[0]+(move.x-start[0])*part/parts, 1)
                y = round(start[1]+(move.y-start[1])*part/parts, 1)
                emit(Command(x, y, "stitch", move.layer_id, move.region_id,move.phase))
        else:
            emit(move)
    return commands, used, split_count


def generate_plan(artwork: Artwork, settings: Settings, *, layers: list[Layer] | None = None,
                  cancel: Event | None = None, progress: Progress | None = None,
                  binary: Path | None = None) -> StitchPlan:
    settings = deepcopy(settings)
    settings.validate()
    check_cancel(cancel)
    if settings.engine != "zigzag":
        raise DigitizeError("Bộ ZigZag cần được chọn rõ ràng trong thiết lập.")
    selected = deepcopy(artwork.layers if layers is None else layers)
    height = artwork.height_mm(settings.width_mm)
    if settings.width_mm > settings.hoop_width_mm+1e-6 or height > settings.hoop_height_mm+1e-6:
        raise DigitizeError("Mẫu vượt khung thêu. Hãy tăng khung hoặc giảm kích thước.")
    executable = Path(binary) if binary is not None else binary_path()
    if not executable.is_file():
        raise DigitizeError("Thiếu bộ ZigZag đi kèm ứng dụng. Hãy giải nén đầy đủ bản portable hoặc chọn Tatami cơ bản.")
    if executable.stat().st_size > 120_000_000:
        raise DigitizeError("Tệp ZigZag không đúng bản đi kèm ứng dụng.")
    digest = hashlib.sha256()
    with executable.open("rb") as stream:
        while block := stream.read(1_048_576):
            check_cancel(cancel)
            digest.update(block)
    binary_sha256 = digest.hexdigest()
    if binary is None and binary_sha256 != EXPECTED_SHA256:
        raise DigitizeError("Tệp ZigZag đã thay đổi hoặc bị hỏng. Hãy giải nén lại bản portable đầy đủ.")
    if progress:
        progress(25, "Đang chuẩn bị hình học cho ZigZag…")
    data, objects, modes, translation, skipped = _svg_input(artwork, settings, selected, cancel)
    try:
        with tempfile.TemporaryDirectory(prefix="muitheu-zigzag-") as temporary:
            folder = Path(temporary)
            version = _run_cli([str(executable.resolve()), "--version"], folder, cancel, timeout=5).strip()
            if version != f"zigzag {ENGINE_VERSION}":
                raise DigitizeError(f"Phiên bản ZigZag chưa được kiểm chứng: {version[:100]}.")
            source, pes = folder / "geometry.svg", folder / "plan.pes"
            sidecar = folder / "plan.pes.objects.json"
            source.write_bytes(data)
            args = [str(executable.resolve()), "convert", str(source), "-o", str(pes),
                    "--objects", "--keep-overlaps", "--hoop", f"{settings.hoop_width_mm:g}x{settings.hoop_height_mm:g}",
                    "--lock", "back:0.4:4" if settings.lock_stitches else "none"]
            if progress:
                progress(40, "ZigZag đang tạo Satin / Tatami / Run…")
            _run_cli(args, folder, cancel, outputs=(pes, sidecar))
            diagnostic = _read_limited(folder / "stderr.log").decode("utf-8", errors="replace")
            moves = _decode(pes, sidecar, objects, translation, cancel)
            moves, guarded = _guard_sewn_paths(moves, artwork, settings, modes, cancel)
            commands, used, splits = _normalize(moves, settings, selected, modes, cancel)
    except DigitizeError:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        raise DigitizeError(f"Không đọc được đầu ra ZigZag: {exc}") from exc
    check_cancel(cancel)
    if not any(c.kind == "stitch" for c in commands):
        raise DigitizeError("Không còn mũi có thể thêu.")
    if any(c.kind == "stitch" and (abs(c.x) > settings.hoop_width_mm/2+0.1
                                   or abs(c.y) > settings.hoop_height_mm/2+0.1) for c in commands):
        raise DigitizeError("Mũi sau bù co rút vượt khung. Hãy chọn khung lớn hơn.")
    warnings = list(artwork.warnings)
    if guarded:
        warnings.append(f"Đã chuyển {guarded} đoạn mũi vượt biên vùng thành đường nhảy; bật Đường nhảy để kiểm tra các đoạn nối.")
    if skipped:
        warnings.append(f"Đã bỏ {skipped} vùng nhỏ hơn {settings.min_area_mm2:g} mm² ở kích thước này.")
    if "auto" == settings.stitch_mode or any(r.stitch_type == "auto" for r in artwork.regions):
        warnings.append("Tự động dùng Satin cho dải đơn hẹp, Tatami cho vùng còn lại; hãy sửa loại mũi riêng nếu cần.")
    if "run" in modes.values():
        warnings.append("Run đi theo biên ngoài và biên lỗ của vùng; không tự tìm đường tâm nét.")
        if settings.underlay:
            warnings.append("Run là mũi chạy viền, không tạo lớp lót riêng; lót chỉ áp dụng Satin/Tatami.")
        if settings.pull_compensation_mm:
            warnings.append("Bù co rút chỉ áp dụng Satin/Tatami; Run giữ đúng đường biên nguồn.")
    if settings.trim_jumps:
        warnings.append("Đã áp dụng ngưỡng cắt 3 mm trên nhóm đường nhảy; cách máy nhận cắt DST cần thêu thử.")
    if settings.lock_stitches:
        warnings.append("ZigZag đặt mũi khóa theo các đoạn thêu của engine; vị trí có thể khác bộ Tatami cơ bản.")
    if splits:
        warnings.append(f"Đã chia thêm {splits} mũi để giữ giới hạn Tatami/Run {settings.stitch_length_mm:g} mm "
                        f"và Satin {settings.satin_max_length_mm:g} mm.")
    messages = [line.strip() for line in diagnostic.splitlines() if line.startswith(("warning:", "error:", "note:"))]
    warnings.extend(f"ZigZag: {line[:250]}" for line in messages[:12])
    info = {"id": "zigzag", "name": "ZigZag nâng cao", "version": ENGINE_VERSION,
            "sha256": binary_sha256,
            "region_stitch_types": modes, "coordinate_units": "mm, +x right, +y down, source centered",
            "guarded_connections": guarded,
            "trim_threshold_mm": 3 if settings.trim_jumps else None,
            "underlay_separated": False}
    if progress:
        progress(90, "Đang dựng ảnh mô phỏng từ mũi đã đọc lại…")
    return StitchPlan(artwork, settings, commands, used, warnings, skipped, info)
