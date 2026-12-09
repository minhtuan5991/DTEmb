from __future__ import annotations

import csv
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import asdict
from math import hypot
from pathlib import Path
from threading import Event

import pyembroidery as emb

from . import APP_NAME, __version__
from .artwork import check_cancel
from .dstcheck import inspect_dst
from .models import DigitizeError, Progress, StitchPlan
from .preview import render_preview
from .production_sheet import write_production_sheet
from .vp3_export import write_vp3

FORMATS = {"dst": emb.write_dst, "pes": emb.write_pes, "exp": emb.write_exp,
           "jef": emb.write_jef, "vp3": write_vp3}


def safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:90]
    if not name:
        return "Mau_theu"
    if name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}:
        name = "_" + name
    return name


def output_stem(plan: StitchPlan) -> str:
    return f"{safe_name(plan.artwork.source_name)}_{plan.settings.width_mm:g}mm"


def bundle_names(stem: str, formats: tuple[str, ...]) -> list[str]:
    return [*(f"{stem}.{fmt}" for fmt in formats), f"{stem}_preview.png",
            f"{stem}_threads.csv", f"{stem}_production.pdf", f"{stem}_report.json"]


def bundle_directory(directory, stem):
    return Path(directory) / safe_name(stem)


def commit_files(staging: Path, targets: list[Path], overwrite: bool):
    """Commit a staged set together and restore previous files on an I/O failure."""
    if not overwrite and any(path.exists() for path in targets):
        raise FileExistsError("Có file trùng tên. Hãy chọn thư mục khác hoặc xác nhận ghi đè.")
    backups, committed = [], []
    try:
        for target in targets:
            if target.exists():
                backup = staging / (target.name+".backup")
                os.replace(target, backup)
                backups.append((target, backup))
        for target in targets:
            os.replace(staging / target.name, target)
            committed.append(target)
    except OSError:
        for target in committed:
            target.unlink(missing_ok=True)
        for target, backup in backups:
            os.replace(backup, target)
        raise


def make_pattern(plan: StitchPlan):
    pattern = emb.EmbPattern()
    # Classic DST headers are ASCII. Preserve Vietnamese in filenames/CSV/report.
    ascii_name = unicodedata.normalize("NFKD", plan.artwork.source_name).encode("ascii", "ignore").decode() or APP_NAME
    pattern.metadata("name", ascii_name[:16])
    def machine_text(value):
        # The PES writer measures string length in characters, not UTF-8 bytes.
        # ASCII avoids malformed fields; full Vietnamese is retained in CSV/JSON.
        value = value.replace("Đ", "D").replace("đ", "d")
        return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()[:120]
    for layer in plan.layers:
        pattern.add_thread({"hex": layer.color, "description": machine_text(layer.name), "catalog": machine_text(layer.code)})
    commands = {"stitch": emb.STITCH, "jump": emb.JUMP, "trim": emb.TRIM,
                "color": emb.COLOR_CHANGE, "end": emb.END}
    for command in plan.commands:
        pattern.add_stitch_absolute(commands[command.kind], round(command.x * 10), round(command.y * 10))
    return pattern


def _verify_readback(plan: StitchPlan, loaded, fmt: str) -> dict:
    needles = [stitch for stitch in loaded.stitches if stitch[2] & emb.COMMAND_MASK == emb.STITCH]
    changes = sum((stitch[2] & emb.COMMAND_MASK) == emb.COLOR_CHANGE for stitch in loaded.stitches)
    if len(needles) != plan.stitch_count or changes != plan.color_changes:
        raise DigitizeError(f"Kiểm tra {fmt.upper()} thất bại: số mũi hoặc số lần đổi chỉ không khớp.")
    expected = (command for command in plan.commands if command.kind == "stitch")
    for index, (command, stitch) in enumerate(zip(expected, needles), 1):
        if (round(command.x * 10), round(command.y * 10)) != (round(stitch[0]), round(stitch[1])):
            raise DigitizeError(f"Kiểm tra {fmt.upper()} thất bại: tọa độ mũi {index:,} không khớp.")
    source_colors = [layer.color.lower() for layer in plan.layers]
    stored_colors = [thread.hex_color().lower() for thread in loaded.threadlist]
    if fmt in {"pes", "vp3"} and stored_colors != source_colors:
        raise DigitizeError(f"Kiểm tra {fmt.upper()} thất bại: bảng màu RGB không khớp.")
    if fmt == "jef":
        from pyembroidery.EmbThreadJef import get_thread_set
        catalog_colors = {thread.hex_color().lower() for thread in get_thread_set() if thread is not None}
        if len(stored_colors) != len(source_colors) or any(color not in catalog_colors for color in stored_colors):
            raise DigitizeError("Kiểm tra JEF thất bại: bảng chỉ Janome không hợp lệ.")
    palette_mode = "rgb" if fmt in {"pes", "vp3"} else "janome_catalog" if fmt == "jef" else "not_stored"
    return {"stitches": len(needles), "color_changes": changes, "coordinates_match": True,
            "coordinate_precision_mm": 0.1, "palette_mode": palette_mode,
            "source_rgb": source_colors, "stored_rgb": stored_colors,
            "rgb_preserved": stored_colors == source_colors if stored_colors else None}


def _writer_settings(plan: StitchPlan, fmt: str) -> dict:
    # The Tatami length control does not cap a Satin column. The engine has
    # already generated the final needle stream; a writer must not resample it.
    axis_limit = {"dst": 121, "pes": 2047, "exp": 127, "jef": 127, "vp3": 255}[fmt]
    previous = (0, 0)
    maximum = 1.0
    for command in plan.commands:
        position = (round(command.x * 10), round(command.y * 10))
        if command.kind == "stitch":
            dx, dy = position[0] - previous[0], position[1] - previous[1]
            if max(abs(dx), abs(dy)) > axis_limit:
                raise DigitizeError(f"Mũi dài vượt giới hạn mã hóa {fmt.upper()}; cần tạo lại mũi trong app trước khi xuất.")
            maximum = max(maximum, hypot(dx, dy))
        previous = position
    result = {"max_stitch": maximum + 0.000001}
    if fmt == "pes":
        result["version"] = 6
    return result


def _export_flat(plan: StitchPlan, directory: str | Path, *, formats: tuple[str, ...] = ("dst", "pes"),
                  overwrite: bool = False, cancel: Event | None = None,
                  progress: Progress | None = None, stem_override: str | None = None) -> list[Path]:
    from .preflight import inspect_plan
    issues=inspect_plan(plan,cancel=cancel)
    if any(issue.severity=="error" for issue in issues):
        raise DigitizeError("Cần sửa lỗi kiểm tra trước xuất: "+next(issue.title for issue in issues if issue.severity=="error"))
    if not formats or any(fmt not in FORMATS for fmt in formats) or len(set(formats)) != len(formats):
        raise DigitizeError("Chọn định dạng xuất hợp lệ: DST, PES, EXP, JEF hoặc VP3.")
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    stem = safe_name(stem_override) if stem_override is not None else output_stem(plan)
    names = bundle_names(stem, formats)
    targets = [destination / name for name in names]
    if not overwrite and any(path.exists() for path in targets):
        raise FileExistsError("Bộ file đã tồn tại. Chọn thư mục khác hoặc xác nhận ghi đè.")
    pattern = make_pattern(plan)
    roundtrip = {}
    with tempfile.TemporaryDirectory(prefix=".muitheu-", dir=destination) as staging_dir:
        staging = Path(staging_dir)
        for fmt in formats:
            check_cancel(cancel)
            if progress:
                progress(30, f"Đang ghi {fmt.upper()}…")
            settings = _writer_settings(plan, fmt)
            FORMATS[fmt](pattern, str(staging / f"{stem}.{fmt}"), settings)
            loaded = emb.read(str(staging / f"{stem}.{fmt}"))
            roundtrip[fmt] = _verify_readback(plan, loaded, fmt)
            if fmt == "dst":
                independent = inspect_dst(staging / f"{stem}.dst")
                if independent["stitches"] != plan.stitch_count or independent["color_changes"] != plan.color_changes:
                    raise DigitizeError("Bộ đọc DST nhị phân phát hiện số lệnh không khớp.")
                roundtrip[fmt].update(independent)
        check_cancel(cancel)
        if progress:
            progress(65, "Đang ghi ảnh mô phỏng và bảng chỉ…")
        render_preview(plan, cancel=cancel).save(staging / f"{stem}_preview.png")
        with (staging / f"{stem}_threads.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Thứ tự", "Lớp", "Tên chỉ", "Mã chỉ", "Màu HEX", "Số mũi"])
            for order, layer in enumerate(plan.layers, 1):
                # Treat editable text as text when opened in spreadsheet software.
                clean = lambda value: "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value
                writer.writerow([order, layer.id, clean(layer.name), clean(layer.code), layer.color, plan.layer_stitches(layer.id)])
        check_cancel(cancel)
        if progress:
            progress(85, "Đang ghi phiếu sản xuất PDF…")
        production = write_production_sheet(plan, staging / f"{stem}_production.pdf",
                                            preview_path=staging / f"{stem}_preview.png",
                                            formats=formats, cancel=cancel)
        report = {
            "app": APP_NAME, "version": __version__, "source": plan.artwork.source_name,
            "settings": plan.settings.to_dict(), "bounds_mm": plan.bounds,
            "routing_version": plan.artwork.routing_version,
            "vector_preparation": plan.artwork.vector_info or None,
            "regions": [{"id": region.id, "layer_id": region.layer_id, "stitch_type": region.stitch_type,
                         "angle_deg": region.angle_deg,"style":asdict(region.style),
                         "entry_px":region.entry_px,"exit_px":region.exit_px,
                         "satin_rails":region.satin_rails,"satin_rungs":region.satin_rungs} for region in plan.artwork.regions],
            "geometry_edited":plan.artwork.geometry_edited,
            "design_info":plan.artwork.design_info,
            "engine_info": dict(getattr(plan, "engine_info", {}) or {}),
            "production": production,
            "stitches": plan.stitch_count, "jumps": plan.jump_count,
            "color_changes": plan.color_changes, "layers": [asdict(layer) for layer in plan.layers],
            "warnings": plan.warnings, "readback": roundtrip,
            "preflight": [asdict(issue) for issue in issues],
            "verification": "Đã đối chiếu từng tọa độ mũi và số lần đổi chỉ bằng thư viện; DST còn được kiểm tra bằng bộ đọc nhị phân riêng nếu có xuất. Chưa thêu thử hoặc nghiệm thu bằng phần mềm xưởng. DST/EXP không nhúng RGB; JEF dùng màu Janome gần nhất.",
        }
        (staging / f"{stem}_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        check_cancel(cancel)
        commit_files(staging, targets, overwrite)
    if progress:
        progress(100, "Đã xuất bộ file.")
    return targets


def export_bundle(plan: StitchPlan, directory: str | Path, *, formats=("dst", "pes"),
                  overwrite=False, cancel=None, progress=None, stem_override=None, subfolder=True):
    """Keep each complete production set in its own named folder by default."""
    stem=safe_name(stem_override) if stem_override is not None else output_stem(plan)
    destination=bundle_directory(directory,stem) if subfolder else Path(directory)
    existed=destination.exists()
    try:
        return _export_flat(plan,destination,formats=formats,overwrite=overwrite,cancel=cancel,
                            progress=progress,stem_override=stem)
    except BaseException:
        if subfolder and not existed:
            try:destination.rmdir()  # Remove only our empty folder; never existing data.
            except OSError:pass
        raise

