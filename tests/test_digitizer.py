import csv
import json
from dataclasses import replace
from threading import Event

import pyembroidery as emb
import pytest
from PIL import Image, ImageDraw
from shapely import affinity
from shapely.geometry import LineString

from muitheu.artwork import load_artwork
from muitheu.dstcheck import inspect_dst
from muitheu.export import export_bundle, output_stem
from muitheu.models import Cancelled, DigitizeError, Settings
from muitheu.preview import render_preview
from muitheu.project import load_project, save_project
from muitheu.samples import badge, holes
from muitheu.stitches import generate_plan


@pytest.fixture(scope="module")
def badge_art():
    return load_artwork(badge(), 4, name="Huy hiệu bất đối xứng")


@pytest.fixture(scope="module")
def hole_art():
    return load_artwork(holes(), 2, name="Chữ O có lỗ")


def test_transparent_crop_and_opaque_white(hole_art):
    assert hole_art.original_size == (600, 340)
    assert hole_art.image.size == (531, 261)
    assert {layer.color for layer in hole_art.layers} == {"#285b4b", "#ffffff"}
    assert len(hole_art.regions) == 3
    green = next(layer.id for layer in hole_art.layers if layer.color == "#285b4b")
    rings = [region for region in hole_art.regions if region.layer_id == green]
    assert all(len(region.geometry_px.interiors) == 1 for region in rings)


def test_no_stitch_crosses_hole_or_empty_space(hole_art):
    plan = generate_plan(hole_art, Settings(colors=2, angle_deg=27))
    scale = 80 / hole_art.image.width
    geometries = {r.id: affinity.translate(affinity.scale(r.geometry_px, scale, scale, origin=(0, 0)),
                                           -40, -hole_art.height_mm(80)/2).buffer(0.09)
                  for r in hole_art.regions}
    previous = (0, 0)
    for command in plan.commands:
        point = command.x, command.y
        if command.kind == "stitch" and previous != point:
            assert LineString([previous, point]).difference(geometries[command.region_id]).length < 0.01
        previous = point
    preview = render_preview(plan)
    # Transparent left O centre and opaque white right O centre.
    assert preview.getpixel((round(115 / 531 * preview.width), preview.height//2))[3] == 0
    assert preview.getpixel((round(415 / 531 * preview.width), preview.height//2))[3] > 0


def test_two_disconnected_regions_never_have_sewn_bridge():
    image = Image.new("RGBA", (300, 100))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 80, 99), fill="#285b4b")
    draw.rectangle((220, 0, 299, 99), fill="#285b4b")
    art = load_artwork(image, 1)
    plan = generate_plan(art, Settings(colors=1, angle_deg=0))
    previous = (0, 0)
    for command in plan.commands:
        if command.kind == "stitch":
            assert not (previous[0] < -10 and command.x > 10)
        previous = command.x, command.y
    assert plan.jump_count >= 2


def test_sizes_recompute_density_and_extent(badge_art):
    counts = []
    for width in (60, 80, 100):
        plan = generate_plan(badge_art, Settings(width_mm=width, hoop_width_mm=200, hoop_height_mm=200))
        bounds = plan.bounds
        assert abs(bounds[2] - bounds[0] - width) <= 0.5
        assert abs(bounds[3] - bounds[1] - badge_art.height_mm(width)) <= 0.5
        assert plan.color_changes == 3
        counts.append(plan.stitch_count)
    assert counts[0] < counts[1] < counts[2]
    assert counts[-1] / counts[0] > 2  # Scaling actual stitches alone would leave count unchanged.


@pytest.mark.parametrize("format", ["dst", "pes"])
def test_machine_readback_and_thread_report(tmp_path, badge_art, format):
    plan = generate_plan(badge_art, Settings())
    files = export_bundle(plan, tmp_path, formats=(format,))
    loaded = emb.read(str(files[0]))
    original = [(round(c.x*10), round(c.y*10)) for c in plan.commands if c.kind == "stitch"]
    readback = [(round(s[0]), round(s[1])) for s in loaded.stitches if s[2] & emb.COMMAND_MASK == emb.STITCH]
    assert readback == original  # Checks orientation and every coordinate, not just extents.
    with files[2].open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    assert len(rows) == 5
    assert sum(int(row[5]) for row in rows[1:]) == plan.stitch_count
    if format == "dst":
        info = inspect_dst(files[0], include_commands=True)
        assert info["color_changes"] == 3
        assert info["max_stitch_mm"] <= plan.settings.stitch_length_mm + 0.01
        assert [(c["x"], c["y"]) for c in info["commands"] if c["kind"] == "stitch"] == [(x/10, y/10) for x, y in original]


def test_reorder_recolor_preserves_regions(tmp_path, badge_art):
    regions_before = [(r.id, r.geometry_px.wkb) for r in badge_art.regions]
    layers = [replace(layer) for layer in reversed(badge_art.layers)]
    layers[0].color, layers[0].name, layers[0].code = "#ff0044", "Đỏ mới", "C-123"
    plan = generate_plan(badge_art, Settings(angle_deg=42), layers=layers)
    assert plan.layers[0].color == "#ff0044"
    assert plan.layers[0].id == layers[0].id
    assert [(r.id, r.geometry_px.wkb) for r in badge_art.regions] == regions_before
    files = export_bundle(plan, tmp_path)
    loaded = emb.read(str(files[1]))
    assert loaded.threadlist[0].hex_color().lower() == "#ff0044"
    assert loaded.threadlist[0].description == "Do moi"
    with files[3].open(encoding="utf-8-sig", newline="") as stream:
        assert list(csv.reader(stream))[1][2] == "Đỏ mới"


def test_project_roundtrip_keeps_image_geometry_and_edits(tmp_path, hole_art):
    layers = [replace(layer, name="Tên chỉ tiếng Việt", code="ABC") for layer in hole_art.layers]
    settings = Settings(colors=2, width_mm=60, angle_deg=-35, underlay=True, lock_stitches=True)
    path = tmp_path / "Dự án có dấu.muitheu"
    save_project(path, hole_art, settings, layers)
    art, loaded_settings = load_project(path)
    assert loaded_settings == settings
    assert art.layers == layers
    assert art.image.tobytes() == hole_art.image.tobytes()
    assert art.routing_version == hole_art.routing_version == 2
    assert [(r.id, r.geometry_px.wkb) for r in art.regions] == [(r.id, r.geometry_px.wkb) for r in hole_art.regions]
    plan = generate_plan(art, loaded_settings)
    assert any(c.phase == "underlay" for c in plan.commands)
    for region in art.regions:
        phases = [c.phase for c in plan.commands if c.region_id == region.id]
        if "underlay" in phases:
            assert phases.index("fill") > max(i for i, phase in enumerate(phases) if phase == "underlay")


@pytest.mark.parametrize("settings", [Settings(width_mm=float("nan")), Settings(colors=0),
                                      Settings(row_spacing_mm=0.1), Settings(width_mm=100)])
def test_invalid_or_oversized_design(badge_art, settings):
    with pytest.raises(DigitizeError):
        generate_plan(badge_art, settings)


def test_bad_inputs_and_cancellation(tmp_path, badge_art):
    with pytest.raises(DigitizeError, match="PNG rỗng"):
        load_artwork(Image.new("RGBA", (30, 30)), 4)
    broken = tmp_path / "ảnh hỏng.png"
    broken.write_bytes(b"broken png")
    with pytest.raises(DigitizeError, match="Không đọc"):
        load_artwork(broken)
    cancel = Event()
    cancel.set()
    with pytest.raises(Cancelled):
        generate_plan(badge_art, Settings(), cancel=cancel)
    with pytest.raises(DigitizeError):
        load_project(broken)


def test_failed_or_cancelled_export_preserves_existing_files(tmp_path, badge_art, monkeypatch):
    import muitheu.export as exporter
    plan = generate_plan(badge_art, Settings())
    files = export_bundle(plan, tmp_path)
    before = {file.name: file.read_bytes() for file in files}
    with pytest.raises(FileExistsError):
        export_bundle(plan, tmp_path)
    def fail(*args, **kwargs):
        raise OSError("disk unavailable")
    monkeypatch.setitem(exporter.FORMATS, "pes", fail)
    with pytest.raises(OSError):
        export_bundle(plan, tmp_path, overwrite=True)
    assert before == {file.name: file.read_bytes() for file in files}
    cancel = Event()
    cancel.set()
    with pytest.raises(Cancelled):
        export_bundle(plan, tmp_path, overwrite=True, cancel=cancel)
    assert before == {file.name: file.read_bytes() for file in files}


def test_unicode_source_filename(tmp_path):
    path = tmp_path / "Mẫu thêu Việt Nam.png"
    holes().save(path)
    art = load_artwork(path, 2)
    plan = generate_plan(art, Settings(colors=2))
    files = export_bundle(plan, tmp_path / "Đầu ra")
    assert all(file.is_file() for file in files)
    assert "Mẫu thêu Việt Nam" in files[0].name
    assert json.loads(files[-1].read_text(encoding="utf-8"))["source"] == path.stem


@pytest.mark.parametrize("options", [{"underlay": True, "lock_stitches": True}, {"trim_jumps": True}])
def test_optional_stitches_survive_machine_writers(tmp_path, hole_art, options):
    plan = generate_plan(hole_art, Settings(colors=2, **options))
    files = export_bundle(plan, tmp_path)
    assert len(files) == 6
    assert any(file.name.endswith("_production.pdf") for file in files)
    info = inspect_dst(files[0])
    assert info["stitches"] == plan.stitch_count
    assert info["max_stitch_mm"] <= 3.01


def test_disabled_layer_does_not_leave_extra_color_change(hole_art):
    layers = [replace(layer, enabled=layer.color != "#ffffff") for layer in hole_art.layers]
    plan = generate_plan(hole_art, Settings(colors=2), layers=layers)
    assert len(plan.layers) == 1
    assert plan.color_changes == 0
    with pytest.raises(DigitizeError):
        generate_plan(hole_art, Settings(colors=2), layers=[replace(layer, enabled=False) for layer in layers])


def test_commit_failure_rolls_back_whole_bundle(tmp_path, hole_art, monkeypatch):
    import muitheu.export as exporter
    plan = generate_plan(hole_art, Settings(colors=2))
    files = export_bundle(plan, tmp_path)
    before = {file.name: file.read_bytes() for file in files}
    real_replace = exporter.os.replace
    def fail_commit(source, destination):
        if str(source).endswith("_preview.png") and Path(source).parent != files[0].parent:
            raise OSError("simulated failure while committing")
        return real_replace(source, destination)
    from pathlib import Path
    monkeypatch.setattr(exporter.os, "replace", fail_commit)
    with pytest.raises(OSError, match="simulated"):
        export_bundle(plan, tmp_path, overwrite=True)
    assert before == {file.name: file.read_bytes() for file in files}


def test_cancellation_during_generation(hole_art):
    cancel = Event()
    def progress(*args):
        cancel.set()
    with pytest.raises(Cancelled):
        generate_plan(hole_art, Settings(colors=2), cancel=cancel, progress=progress)

