from copy import deepcopy
from dataclasses import replace
import json
import hashlib
from math import hypot
from pathlib import Path
import subprocess
import sys
from threading import Event, Timer
import time

import pyembroidery as emb
import pytest
from PIL import Image
from shapely import affinity
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

from muitheu.artwork import load_artwork
from muitheu.engines import generate_plan
from muitheu.export import export_bundle
from muitheu.models import Artwork, Cancelled, DigitizeError, Layer, Region, Settings
from muitheu.project import load_project, save_project
from muitheu.samples import badge, holes
from muitheu import zigzag_engine as zigzag


def art_with_regions(regions, layers=None):
    layers = layers or [Layer("thread-a", "#245847", "Chỉ A")]
    return Artwork(None, "Hình học kiểm tra", Image.new("RGBA", (100, 100)),
                   (100, 100), (0, 0, 100, 100), layers, regions)


def advanced(**kwargs):
    return Settings(engine="zigzag", width_mm=80, hoop_width_mm=200, hoop_height_mm=200, **kwargs)


@pytest.fixture(scope="module")
def zigzag_holes():
    if not zigzag.binary_path().is_file():
        pytest.skip("Official ZigZag binary is not bundled in this checkout")
    art = load_artwork(holes(), 2)
    return generate_plan(art, advanced(colors=2, angle_deg=27))


def test_gateway_native_baseline_is_unchanged():
    # Existing projects retain their stored geometry. Fresh PNGs intentionally
    # use the corrected, non-overlapping shared-edge segmentation from 0.3.
    art, settings = load_project(Path(__file__).resolve().parents[1] / "examples/legacy/Huy_hieu_Saigon_0.1.2.muitheu")
    assert art.routing_version == 1
    plan = generate_plan(art, settings)
    assert plan.stitch_count == 12364
    assert plan.color_changes == 3
    assert plan.engine_info["id"] == "native"
    encoded = json.dumps([[c.x, c.y, c.kind, c.layer_id, c.region_id, c.phase] for c in plan.commands],
                         separators=(",", ":")).encode("utf-8")
    expected = (Path(__file__).resolve().parents[1]/"examples/legacy/Huy_hieu_Saigon_0.1.2.commands.sha256").read_text().strip()
    assert hashlib.sha256(encoded).hexdigest() == expected


@pytest.mark.parametrize("changes", [{"stitch_mode": "auto"}, {"stitch_mode": "satin"},
                                     {"stitch_mode": "run"}])
def test_native_rejects_unsupported_requests(changes):
    with pytest.raises(DigitizeError, match="ZigZag"):
        generate_plan(load_artwork(holes(), 2), Settings(colors=2, **changes))


def test_native_does_not_ignore_region_override():
    art = load_artwork(holes(), 2)
    art.regions[0].stitch_type = "satin"
    with pytest.raises(DigitizeError, match="ZigZag"):
        generate_plan(art, Settings(colors=2))


@pytest.mark.parametrize("changes", [{"engine": "unknown"}, {"stitch_mode": "unknown"},
                                     {"pull_compensation_mm": -0.1}, {"pull_compensation_mm": float("nan")},
                                     {"satin_spacing_mm": 0}, {"satin_max_length_mm": 13}])
def test_new_settings_validation(changes):
    with pytest.raises(DigitizeError):
        Settings(**changes).validate()


def test_project_advanced_roundtrip_and_old_file_defaults(tmp_path):
    art = load_artwork(holes(), 2)
    art.regions[0].stitch_type = "satin"
    settings = advanced(stitch_mode="auto", pull_compensation_mm=0.2, satin_spacing_mm=0.35,
                        satin_max_length_mm=6.5)
    path = tmp_path / "Mẫu thử.muitheu"
    save_project(path, art, settings, art.layers)
    loaded, options = load_project(path)
    assert options == settings
    assert loaded.regions[0].stitch_type == "satin"
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("engine", "stitch_mode", "pull_compensation_mm", "satin_spacing_mm", "satin_max_length_mm"):
        data["settings"].pop(key)
    for region in data["regions"]:
        region.pop("stitch_type")
    path.write_text(json.dumps(data), encoding="utf-8")
    old_art, old_settings = load_project(path)
    assert old_settings.engine == "native" and old_settings.stitch_mode == "tatami"
    assert all(region.stitch_type == "inherit" for region in old_art.regions)


def test_missing_or_modified_engine_has_no_fallback(tmp_path, monkeypatch):
    art = load_artwork(holes(), 2)
    missing = tmp_path / "missing.exe"
    monkeypatch.setattr(zigzag, "binary_path", lambda: missing)
    with pytest.raises(DigitizeError, match="Thiếu"):
        generate_plan(art, advanced())
    missing.write_bytes(b"not the bundled binary")
    with pytest.raises(DigitizeError, match="thay đổi|bị hỏng"):
        generate_plan(art, advanced())


def test_white_holes_region_mapping_and_every_sewn_segment(zigzag_holes):
    plan = zigzag_holes
    art = plan.artwork
    white = next(layer for layer in plan.layers if layer.color == "#ffffff")
    assert plan.layer_stitches(white.id) > 0
    assert plan.engine_info["sha256"] == zigzag.EXPECTED_SHA256
    assert {c.region_id for c in plan.commands if c.kind == "stitch"} == {r.id for r in art.regions}
    scale = plan.settings.width_mm / art.image.width
    geometries = {r.id: affinity.translate(affinity.scale(r.geometry_px, scale, scale, origin=(0, 0)),
                                          -40, -art.height_mm(80)/2).buffer(0.12)
                  for r in art.regions}
    previous = (0, 0)
    for command in plan.commands:
        point = command.x, command.y
        if command.kind == "stitch" and previous != point:
            assert LineString([previous, point]).difference(geometries[command.region_id]).length < 0.02
        previous = point


@pytest.mark.parametrize("format", ["dst", "pes", "exp", "jef", "vp3"])
def test_every_coordinate_survives_machine_export(tmp_path, zigzag_holes, format):
    files = export_bundle(zigzag_holes, tmp_path / format, formats=(format,))
    machine = next(p for p in files if p.suffix == "."+format)
    loaded = emb.read(str(machine))
    expected = [(round(c.x*10), round(c.y*10)) for c in zigzag_holes.commands if c.kind == "stitch"]
    actual = [(round(s[0]), round(s[1])) for s in loaded.stitches if s[2] & emb.COMMAND_MASK == emb.STITCH]
    assert actual == expected


def test_disabled_layer_preserves_source_placement_and_custom_rgb():
    art = art_with_regions([Region("a", "thread-a", box(10, 10, 30, 20)),
                            Region("b", "thread-b", box(70, 70, 90, 90))],
                           [Layer("thread-a", "#ff0044", "Đỏ"), Layer("thread-b", "#ffffff", "Trắng", enabled=False)])
    plan = generate_plan(art, advanced(angle_deg=0))
    assert plan.layers[0].color == "#ff0044"
    assert len(plan.layers) == 1 and plan.color_changes == 0
    x0, y0, x1, y1 = plan.bounds
    assert (x0, x1) == pytest.approx((-32, -16), abs=0.1)
    assert (y0, y1) == pytest.approx((-32, -24), abs=0.45)


def test_manual_types_and_auto_are_preserved():
    art = art_with_regions([Region("strip", "thread-a", box(5, 5, 85, 11), "satin"),
                            Region("edge", "thread-a", box(5, 35, 35, 65), "run"),
                            Region("fill", "thread-a", box(60, 35, 95, 70), "tatami")])
    plan = generate_plan(art, advanced(stitch_mode="auto", satin_max_length_mm=7))
    assert plan.engine_info["region_stitch_types"] == {"strip": "satin", "edge": "run", "fill": "tatami"}
    lengths = []
    previous = (0, 0)
    for c in plan.commands:
        if c.kind == "stitch" and c.region_id == "strip":
            lengths.append(hypot(c.x-previous[0], c.y-previous[1]))
        if c.kind == "stitch" and c.region_id == "edge":
            assert min(abs(c.x+36), abs(c.x+12), abs(c.y+12), abs(c.y-12)) < 0.11
        previous = c.x, c.y
    assert 3 < max(lengths) <= 7.01  # Default Tatami 3mm must not cut Satin spans.
    assert zigzag._auto_type(box(0, 0, 30, 3)) == "satin"
    assert zigzag._auto_type(box(0, 0, 20, 20)) == "tatami"
    assert zigzag._auto_type(Polygon([(0, 0), (30, 0), (30, 3), (0, 3)],
                                    [[(10, 1), (20, 1), (20, 2), (10, 2)]])) == "tatami"


def test_underlay_locks_trim_and_compensation_are_effective():
    art = art_with_regions([Region("a", "thread-a", box(5, 10, 45, 16), "satin"),
                            Region("b", "thread-a", box(65, 10, 95, 16), "satin")])
    base = generate_plan(art, advanced(angle_deg=0))
    raised = generate_plan(art, advanced(angle_deg=0, underlay=True, lock_stitches=True, trim_jumps=True,
                                        pull_compensation_mm=0.3))
    assert raised.stitch_count > base.stitch_count
    assert any(c.kind == "trim" for c in raised.commands)
    assert not any(c.kind == "trim" for c in base.commands)
    assert raised.bounds[3]-raised.bounds[1] > base.bounds[3]-base.bounds[1]+0.3
    assert any("3 mm" in warning for warning in raised.warnings)


def test_run_options_are_reported_not_silently_ignored():
    art = art_with_regions([Region("run", "thread-a", box(10, 10, 60, 40))])
    plan = generate_plan(art, advanced(stitch_mode="run", underlay=True, pull_compensation_mm=0.3))
    assert any("không tạo lớp lót" in warning for warning in plan.warnings)
    assert any("Run giữ đúng" in warning for warning in plan.warnings)


def test_process_cancellation_timeout_and_error_are_actionable(tmp_path):
    cancel = Event()
    timer = Timer(0.15, cancel.set)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(Cancelled):
            zigzag._run_cli([sys.executable, "-c", "import time; time.sleep(10)"], tmp_path, cancel)
    finally:
        timer.cancel()
    assert time.monotonic()-started < 3
    with pytest.raises(DigitizeError, match="thời gian"):
        zigzag._run_cli([sys.executable, "-c", "import time; time.sleep(10)"], tmp_path, None, timeout=0.1)
    with pytest.raises(DigitizeError, match="fixture failure"):
        zigzag._run_cli([sys.executable, "-c", "import sys; sys.stderr.write('fixture failure'); sys.exit(2)"],
                        tmp_path, None)


def test_cancellation_before_generation_does_not_launch_engine(monkeypatch):
    cancel = Event()
    cancel.set()
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("must not launch"))
    with pytest.raises(Cancelled):
        generate_plan(art_with_regions([Region("a", "thread-a", box(0, 0, 100, 100))]), advanced(), cancel=cancel)


def test_output_file_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(zigzag, "MAX_FILE_BYTES", 10)
    path = tmp_path / "oversized"
    path.write_bytes(b"01234567890")
    with pytest.raises(DigitizeError, match="giới hạn"):
        zigzag._read_limited(path)
