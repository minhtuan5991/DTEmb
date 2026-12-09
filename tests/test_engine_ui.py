from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from muitheu.theme import configure_app
from muitheu.models import Settings
from muitheu.ui import ExportDialog, MainWindow


def ready(qtbot, window):
    qtbot.waitUntil(lambda: window.export_button.isEnabled(), timeout=30000)


@pytest.fixture
def window(qtbot, tmp_path):
    configure_app(QApplication.instance())
    image = Image.new("RGBA", (120, 80))
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 65, 65), fill="#285b4b")
    draw.rectangle((87, 10, 90, 65), fill="#b97335")
    source = tmp_path / "Hai vùng màu.png"
    image.save(source)
    current = MainWindow(source, demo=False)
    current.apply_settings(Settings())
    qtbot.addWidget(current, before_close_func=lambda widget: setattr(widget, "dirty", False))
    current.show()
    ready(qtbot, current)
    yield current
    current.dirty = False
    current.close()


def set_data(combo, value):
    index = combo.findData(value)
    assert index >= 0
    combo.setCurrentIndex(index)


def select_region(window, region_id=None):
    for i in range(window.tree.topLevelItemCount()):
        layer = window.tree.topLevelItem(i)
        for j in range(layer.childCount()):
            child = layer.child(j)
            current = child.data(0, Qt.ItemDataRole.UserRole+1)
            if region_id is None or current == region_id:
                layer.setExpanded(True)
                window.tree.setCurrentItem(child)
                return current
    raise AssertionError("Không tìm thấy vùng thử")


def test_engine_region_override_rebuild_and_project_reload(qtbot, tmp_path, window):
    assert window.settings().engine == "native"
    set_data(window.engine_combo, "zigzag")
    set_data(window.stitch_mode_combo, "auto")
    window.pull_spin.setValue(0.15)
    window.satin_length_spin.setValue(8)
    assert not window.export_button.isEnabled()
    ready(qtbot, window)
    region_id = select_region(window)
    previous_artwork = window.artwork
    previous_plan = window.plan
    assert window.region_editor.isVisible()
    set_data(window.region_mode_combo, "run")
    assert not window.export_button.isEnabled()
    assert window.artwork is not previous_artwork
    assert next(r for r in previous_artwork.regions if r.id == region_id).stitch_type == "inherit"
    assert next(r for r in previous_plan.artwork.regions if r.id == region_id).stitch_type == "inherit"
    ready(qtbot, window)
    assert window.plan.settings.engine == "zigzag"
    assert window.plan.settings.stitch_mode == "auto"
    assert next(r for r in window.plan.artwork.regions if r.id == region_id).stitch_type == "run"
    window.project_path = tmp_path / "Mẫu mũi riêng.muitheu"
    assert window.save()
    window.open_source(window.project_path)
    ready(qtbot, window)
    select_region(window, region_id)
    assert window.engine_combo.currentData() == "zigzag"
    assert window.stitch_mode_combo.currentData() == "auto"
    assert window.region_mode_combo.currentData() == "run"
    assert window.pull_spin.value() == 0.15
    assert window.satin_length_spin.value() == 8


def test_native_incompatible_settings_have_recovery_without_erasing_edits(qtbot, window):
    set_data(window.engine_combo, "zigzag")
    set_data(window.stitch_mode_combo, "run")
    ready(qtbot, window)
    region_id = select_region(window)
    set_data(window.region_mode_combo, "run")
    ready(qtbot, window)
    set_data(window.engine_combo, "native")
    qtbot.waitUntil(lambda: window.message.objectName() == "error", timeout=15000)
    assert not window.export_button.isEnabled()
    assert window.stitch_mode_combo.currentData() == "run"
    assert next(r for r in window.artwork.regions if r.id == region_id).stitch_type == "run"
    assert window.advanced_engine_button.isVisible()
    window.advanced_engine_button.click()
    ready(qtbot, window)
    assert window.plan.settings.engine == "inkstitch"
    assert window.plan.settings.stitch_mode == "run"


def test_playback_uses_actual_needle_commands_and_keeps_view(qtbot, window):
    canvas = window.canvas
    plan, token = window.plan, window.token
    canvas.zoom_by(1.5)
    canvas.pan = QPointF(17, -12)
    target = min(200, plan.stitch_count-1)
    window.playback_slider.setValue(target)
    needles = [c for c in plan.commands if c.kind == "stitch"]
    assert canvas.playback_position == target
    assert canvas._playback_drawn == target
    assert canvas.playback_point == QPointF(needles[target-1].x, needles[target-1].y)
    assert sum(c.kind == "stitch" for c in plan.commands[:canvas._playback_command]) == target
    window.set_mode("compare")
    window.play_button.click()
    qtbot.waitUntil(lambda: window.playback_slider.value() > target)
    window.play_button.click()
    assert not window.playback_timer.isActive()
    assert canvas.zoom == 1.5 and canvas.pan == QPointF(17, -12)
    assert window.plan is plan and window.token == token
    assert window.export_button.isEnabled()
    # A backwards seek must rebuild the prefix, never leave future stitches behind.
    window.playback_slider.setValue(3)
    assert canvas._playback_drawn == 3
    assert canvas.playback_point == QPointF(needles[2].x, needles[2].y)
    window.set_mode("original")
    assert not window.playback_timer.isActive()


def test_cad_and_shaded_replay_share_the_same_prefix_and_refresh_is_explicit(qtbot, window):
    from muitheu.preview import StitchRenderer
    canvas = window.canvas
    plan, token = window.plan, window.token
    assert "cad" in window.view_buttons
    assert not canvas.cad.isNull() and canvas.cad.toImage() != canvas.preview.toImage()
    window.set_mode("cad")
    window.playback_slider.setValue(20)
    assert window.token == token and window.plan is plan
    assert canvas.playback_position == 20 and canvas._playback_drawn == 20
    x0, y0, x1, y1 = canvas._preview_bounds
    renderer = StitchRenderer(plan, canvas.preview.width()/(x1-x0))
    for command in plan.commands[:canvas._playback_command]:
        renderer.command(command)
    frame = renderer.snapshot()
    rendered = canvas._playback_image.convertToFormat(canvas._playback_image.Format.Format_RGBA8888)
    assert bytes(rendered.constBits()) == frame.tobytes()
    window.set_mode("stitches")
    assert canvas.playback_position == 20
    window.resegment_button.click()
    assert window.token > token and not window.export_button.isEnabled()
    ready(qtbot, window)
    assert window.plan is not plan


def wheel(widget, delta=-120):
    local = QPointF(widget.rect().center())
    event = QWheelEvent(local, QPointF(widget.mapToGlobal(local.toPoint())), QPoint(), QPoint(0, delta),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


def test_new_controls_ignore_hover_wheel_and_presets_are_explicit(qtbot, window):
    for combo in (window.engine_combo, window.stitch_mode_combo):
        before = combo.currentIndex()
        combo.setFocus(Qt.FocusReason.OtherFocusReason)
        wheel(combo)
        assert combo.currentIndex() == before
    set_data(window.engine_combo, "zigzag")
    ready(qtbot, window)
    for spin in (window.pull_spin, window.satin_spacing_spin, window.satin_length_spin):
        before = spin.value()
        spin.setFocus(Qt.FocusReason.OtherFocusReason)
        wheel(spin)
        assert spin.value() == before
    before = window.settings()
    set_data(window.fabric_combo, "knit")
    assert window.settings() == before
    assert window.preset_button.isEnabled()
    window.preset_button.click()
    assert not window.export_button.isEnabled()
    ready(qtbot, window)
    assert window.settings().width_mm == before.width_mm
    assert window.settings().colors == before.colors
    assert window.settings().row_spacing_mm == 0.45
    assert window.settings().pull_compensation_mm == 0.25
    assert window.settings().underlay and window.settings().lock_stitches
    window.playback_slider.setValue(3)
    wheel(window.playback_slider)
    assert window.playback_slider.value() == 3


def test_export_formats_keep_existing_defaults_and_require_a_selection(qtbot, window):
    dialog = ExportDialog(window.plan, window)
    qtbot.addWidget(dialog)
    assert dialog.formats() == ("dst", "pes")
    assert tuple(dialog.format_checks) == ("dst", "pes", "exp", "jef", "vp3")
    dialog.exp.setChecked(True)
    assert dialog.formats() == ("dst", "pes", "exp")
    for control in dialog.format_checks.values():
        control.setChecked(False)
    assert not dialog.confirm.isEnabled()
    dialog.vp3.setChecked(True)
    assert dialog.confirm.isEnabled() and dialog.formats() == ("vp3",)
