import json
from dataclasses import replace
from pathlib import Path

import pyembroidery as emb
import pytest
from pypdf import PdfReader

from muitheu.artwork import load_artwork
from muitheu.export import FORMATS, bundle_names, export_bundle, output_stem
from muitheu.models import Command, DigitizeError, Settings
from muitheu.presets import FABRIC_PRESETS, PRESETS, apply_preset
from muitheu.production_sheet import production_summary, write_production_sheet
from muitheu.samples import holes
from muitheu.stitches import generate_plan


def test_vp3_odd_extents_do_not_shift_later_color_blocks(tmp_path, production_plan):
    a, b = (layer.id for layer in production_plan.layers)
    plan = replace(production_plan, commands=[
        Command(-1.1, -2.2, "jump", a), Command(-1.1, -2.2, "stitch", a),
        Command(1.2, 1.9, "stitch", a), Command(1.2, 1.9, "color", b),
        Command(2.0, 0.3, "jump", b), Command(2.0, 0.3, "stitch", b),
        Command(-0.7, 2.1, "stitch", b), Command(-0.7, 2.1, "end", b),
    ])
    files = export_bundle(plan, tmp_path, formats=("vp3",))
    loaded = emb.read(str(files[0]))
    needles = [(round(x), round(y)) for x, y, flag in loaded.stitches if flag & emb.COMMAND_MASK == emb.STITCH]
    assert needles == [(-11, -22), (12, 19), (20, 3), (-7, 21)]


@pytest.fixture(scope="module")
def production_plan():
    art = load_artwork(holes(), 2, name="Phiếu thêu Việt Nam")
    layers = [replace(layer, name=f"Chỉ Việt <{i}>", code=f"MÃ-{i}") for i, layer in enumerate(art.layers, 1)]
    return generate_plan(art, Settings(colors=2, width_mm=40, trim_jumps=True,
                                        lock_stitches=True, underlay=True), layers=layers)


@pytest.mark.parametrize("fmt", ["dst", "pes", "exp", "jef", "vp3"])
def test_every_supported_writer_preserves_needle_coordinates_and_palette_facts(tmp_path, production_plan, fmt):
    files = export_bundle(production_plan, tmp_path, formats=(fmt,))
    machine = files[0]
    loaded = emb.read(str(machine))
    expected = [(round(c.x * 10), round(c.y * 10)) for c in production_plan.commands if c.kind == "stitch"]
    actual = [(round(x), round(y)) for x, y, command in loaded.stitches if command & emb.COMMAND_MASK == emb.STITCH]
    assert actual == expected
    assert sum(command & emb.COMMAND_MASK == emb.COLOR_CHANGE for _, _, command in loaded.stitches) == production_plan.color_changes
    report = json.loads(files[-1].read_text(encoding="utf-8"))
    facts = report["readback"][fmt]
    assert facts["coordinates_match"] is True
    assert facts["stitches"] == len(expected)
    source_rgb = [layer.color for layer in production_plan.layers]
    if fmt in {"pes", "vp3"}:
        assert facts["palette_mode"] == "rgb"
        assert facts["stored_rgb"] == source_rgb
        assert facts["rgb_preserved"] is True
        if fmt == "pes":
            assert machine.read_bytes().startswith(b"#PES0060")
    elif fmt == "jef":
        assert facts["palette_mode"] == "janome_catalog"
        assert facts["stored_rgb"] != source_rgb  # This green maps to a Janome catalog cone.
        assert len(facts["stored_rgb"]) == len(source_rgb)
    else:
        assert facts["palette_mode"] == "not_stored"
        assert facts["stored_rgb"] == []
        assert facts["rgb_preserved"] is None
    assert any(file.name.endswith("_production.pdf") for file in files)


def test_production_pdf_contains_unicode_actual_plan_and_assumption(tmp_path, production_plan):
    plan = replace(production_plan, engine_info={"id": "native", "name": "Tatami nội bộ", "version": "test", "sha256": "a" * 64})
    path = tmp_path / "phiếu.pdf"
    info = write_production_sheet(plan, path, formats=("dst", "jef", "vp3"), assumed_spm=700)
    reader = PdfReader(path)
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert len(reader.pages) == 1
    assert "Phiếu thêu Việt Nam" in text
    assert "Chỉ Việt <1>" in text
    assert "MÃ-1" in text
    assert f"{plan.stitch_count:,}" in text
    assert "700" in text
    assert "Janome" in text
    assert "chưa cộng thời gian" in text
    assert "Tatami nội bộ test" in text
    assert sum(len(page.images) for page in reader.pages) >= 1
    assert info["stitches"] == plan.stitch_count
    assert info["engine_info"] == plan.engine_info
    assert info["estimated_needle_minutes"] == round(plan.stitch_count / 700, 2)
    assert production_summary(plan, 350)["estimated_needle_minutes"] == round(plan.stitch_count / 350, 2)


def test_pdf_failure_and_commit_failure_keep_previous_whole_bundle(tmp_path, production_plan, monkeypatch):
    import muitheu.export as exporter
    files = export_bundle(production_plan, tmp_path, formats=tuple(FORMATS))
    before = {file.name: file.read_bytes() for file in files}
    original_pdf = exporter.write_production_sheet

    def fail_pdf(*args, **kwargs):
        raise OSError("simulated PDF write failure")

    monkeypatch.setattr(exporter, "write_production_sheet", fail_pdf)
    with pytest.raises(OSError, match="PDF write"):
        export_bundle(production_plan, tmp_path, formats=tuple(FORMATS), overwrite=True)
    assert before == {file.name: file.read_bytes() for file in files}
    monkeypatch.setattr(exporter, "write_production_sheet", original_pdf)
    real_replace = exporter.os.replace

    def fail_pdf_commit(source, destination):
        if str(source).endswith("_production.pdf") and Path(source).parent != files[0].parent:
            raise OSError("simulated PDF commit failure")
        return real_replace(source, destination)

    monkeypatch.setattr(exporter.os, "replace", fail_pdf_commit)
    with pytest.raises(OSError, match="PDF commit"):
        export_bundle(production_plan, tmp_path, formats=tuple(FORMATS), overwrite=True)
    assert before == {file.name: file.read_bytes() for file in files}
    assert sorted(file.name for file in files[0].parent.iterdir()) == sorted(before)


def test_coordinate_mismatch_blocks_commit(tmp_path, production_plan, monkeypatch):
    import muitheu.export as exporter
    original_read = exporter.emb.read

    def altered_read(path):
        loaded = original_read(path)
        needle = next(stitch for stitch in loaded.stitches if stitch[2] & emb.COMMAND_MASK == emb.STITCH)
        needle[0] += 1
        return loaded

    monkeypatch.setattr(exporter.emb, "read", altered_read)
    with pytest.raises(DigitizeError, match="tọa độ mũi"):
        export_bundle(production_plan, tmp_path, formats=("exp",))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fmt", ["dst", "pes", "exp", "jef", "vp3"])
def test_satin_span_is_not_split_by_tatami_length_control(tmp_path, production_plan, fmt):
    layer = production_plan.layers[0]
    commands = [Command(-15, -12, "jump", layer.id),
                Command(-15, -12, "stitch", layer.id, phase="satin"),
                Command(-9, -12, "stitch", layer.id, phase="satin"),
                Command(-9, -6, "stitch", layer.id, phase="satin"),
                Command(-9, -6, "end")]
    plan = replace(production_plan, commands=commands, layers=[layer],
                   settings=replace(production_plan.settings, colors=1, stitch_length_mm=3))
    files = export_bundle(plan, tmp_path, formats=(fmt,))
    loaded = emb.read(str(files[0]))
    actual = [(round(x), round(y)) for x, y, command in loaded.stitches if command & emb.COMMAND_MASK == emb.STITCH]
    assert actual == [(-150, -120), (-90, -120), (-90, -60)]


def test_unencodable_needle_is_rejected_instead_of_resampled(tmp_path, production_plan):
    layer = production_plan.layers[0]
    plan = replace(production_plan, layers=[layer], commands=[
        Command(-15, -12, "jump", layer.id), Command(-15, -12, "stitch", layer.id),
        Command(5, -12, "stitch", layer.id), Command(5, -12, "end")])
    with pytest.raises(DigitizeError, match="giới hạn mã hóa DST"):
        export_bundle(plan, tmp_path, formats=("dst",))
    assert not list(tmp_path.iterdir())


def test_pdf_in_collision_names_and_fabric_presets_are_explicit(production_plan):
    assert f"{output_stem(production_plan)}_production.pdf" in bundle_names(output_stem(production_plan), ("dst",))
    original = Settings(width_mm=55, colors=3, angle_deg=31, engine="zigzag", stitch_mode="auto")
    assert set(PRESETS) == {"cotton", "knit", "fleece"}
    for preset in FABRIC_PRESETS:
        updated = apply_preset(original, preset.id)
        assert updated.engine == original.engine
        assert (updated.width_mm, updated.colors, updated.angle_deg) == (55, 3, 31)
        assert updated.pull_compensation_mm == preset.pull_compensation_mm
        assert updated.underlay and updated.lock_stitches
        assert "thêu thử" in preset.recommendation_note
        native = apply_preset(replace(original, engine="native", stitch_mode="tatami"), preset.id)
        assert native.pull_compensation_mm == preset.pull_compensation_mm
    assert original.row_spacing_mm == 0.4
    with pytest.raises(DigitizeError, match="Preset"):
        apply_preset(original, "missing")
