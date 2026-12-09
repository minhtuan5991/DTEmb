from muitheu.models import Settings
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor, QPalette

from muitheu.samples import holes
from muitheu.theme import configure_app
from muitheu.ui import MainWindow


def ready(qtbot, window):
    qtbot.waitUntil(lambda: window.export_button.isEnabled(), timeout=25000)


def test_light_workspace_is_readable_on_dark_windows(qapp):
    dark = QPalette()
    dark.setColor(QPalette.ColorRole.Window, QColor("#202020"))
    dark.setColor(QPalette.ColorRole.Base, QColor("#202020"))
    qapp.setPalette(dark)
    configure_app(qapp)
    assert qapp.palette().color(QPalette.ColorRole.Window).name() == "#f7f8f5"
    assert qapp.palette().color(QPalette.ColorRole.Base).name() == "#ffffff"


def test_current_preview_export_and_project_are_consistent(qtbot, tmp_path):
    configure_app(QApplication.instance())
    source = tmp_path / "Mẫu O.png"
    holes().save(source)
    window = MainWindow(source, demo=False)
    window.apply_settings(Settings())
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    ready(qtbot, window)
    hoop_choices = window.hoop_combo.count()
    count = window.plan.stitch_count
    previous_token = window.token
    window.width_spin.setValue(60)
    assert not window.export_button.isEnabled()
    window.width_spin.setValue(100)
    ready(qtbot, window)
    assert window.token > previous_token
    assert window.plan.settings.width_mm == 100
    assert window.plan.stitch_count > count
    assert window.canvas.plan is window.plan
    # New edits cannot export the preceding preview while a worker is running.
    window.angle_spin.setValue(-40)
    assert not window.export_button.isEnabled()
    ready(qtbot, window)
    assert window.plan.settings.angle_deg == -40
    assert window.hoop_combo.count() == hoop_choices
    layer = window.layers[0]
    window.move_layer(1)
    ready(qtbot, window)
    assert window.plan.layers[1].id == layer.id
    window.project_path = tmp_path / "Chỉnh sửa.muitheu"
    assert window.save()
    assert window.project_path.exists()
    window.dirty = False
    window.close()


def test_responsive_inspectors_focus_and_view_controls(qtbot, tmp_path):
    configure_app(QApplication.instance())
    source = tmp_path / "Mẫu vùng.png"
    holes().save(source)
    window = MainWindow(source, demo=False)
    window.apply_settings(Settings())
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.resize(1440, 900)
    window.show()
    ready(qtbot, window)
    initial_settings = window.settings()
    initial_plan = window.plan
    assert not window._compact_inspector
    window.resize(1024, 720)
    qtbot.waitUntil(lambda: window._compact_inspector)
    assert window.inspector_tabs.count() == 2
    assert not window.right_host.isVisible()
    for name in ("width_spin", "colors_spin", "angle_spin", "spacing_spin", "length_spin"):
        assert not getattr(window, name).visibleRegion().isEmpty()
    assert window.settings() == initial_settings
    assert window.plan is initial_plan
    window.inspector_tabs.setCurrentWidget(window.layer_panel)
    assert window.tree.isVisible()
    window.tree.setCurrentItem(window.tree.topLevelItem(0))
    window.tree.setFocus()
    qtbot.keyClick(window.tree, Qt.Key.Key_Right)
    assert window.tree.topLevelItem(0).isExpanded()
    window.resize(1440, 900)
    qtbot.waitUntil(lambda: not window._compact_inspector)
    assert window.sidebar.isVisible() and window.layer_panel.isVisible()
    assert window.inspector_tabs.count() == 0
    for mode in ("original", "compare", "stitches"):
        window.set_mode(mode)
        assert window.view_buttons[mode].isChecked()
        assert sum(control.isChecked() for control in window.view_buttons.values()) == 1
        assert window.view_actions[mode].isChecked()
    width_before = window.canvas.width()
    window.focus_button.click()
    qtbot.waitUntil(lambda: window.canvas.width() > width_before)
    assert not window.left_host.isVisible() and not window.right_host.isVisible()
    window.resize(1024, 720)
    window.focus_button.click()
    qtbot.waitUntil(lambda: window._compact_inspector and window.left_host.isVisible())
    assert window.inspector_tabs.count() == 2
    assert window.plan is initial_plan
    assert window.export_button.isEnabled()
    window.dirty = False
    window.close()


def test_zoom_stays_under_pointer_and_display_changes_do_not_rebuild(qtbot, tmp_path):
    from PySide6.QtCore import QPointF
    source = tmp_path / "Mẫu phóng to.png"
    holes().save(source)
    window = MainWindow(source, demo=False)
    window.apply_settings(Settings())
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    ready(qtbot, window)
    canvas = window.canvas
    token = window.token
    anchor = QPointF(175, 225)
    before = canvas.view_geometry()
    point_before = (anchor-before["center"])/before["scale"]
    canvas.zoom_by(2, anchor)
    after = canvas.view_geometry()
    point_after = (anchor-after["center"])/after["scale"]
    assert (point_after-point_before).manhattanLength() < 1e-8
    canvas.fit()
    assert canvas.zoom == 1
    window.grid_check.setChecked(False)
    window.jump_check.setChecked(True)
    window.advanced_section.toggle.click()
    assert window.advanced_section.body.isVisible()
    qtbot.waitUntil(lambda: not window.area_spin.visibleRegion().isEmpty())
    assert not canvas.show_grid and canvas.show_jumps
    assert window.token == token
    assert window.export_button.isEnabled()
    window.dirty = False
    window.close()


def test_oversized_hoop_has_direct_recovery(qtbot, tmp_path):
    from PIL import Image
    source = tmp_path / "Mẫu cao.png"
    Image.new("RGBA", (80, 160), "#285b4b").save(source)
    window = MainWindow(demo=False)
    window.apply_settings(Settings())
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.open_source(source)
    window.show()
    qtbot.waitUntil(lambda: window.message.objectName() == "error", timeout=20000)
    assert window.artwork is not None
    assert window.plan is None
    assert window.fit_hoop_button.isVisible()
    assert "vượt khung" in window.hoop_hint.text()
    window.fit_hoop_button.click()
    ready(qtbot, window)
    assert tuple(window.hoop_combo.currentData()) == (130, 180)
    assert not window.fit_hoop_button.isVisible()
    assert window.plan.settings.width_mm == 80
    window.dirty = False
    window.close()


def test_error_empty_png_and_split_region(qtbot, tmp_path):
    source = tmp_path / "Mẫu O.png"
    holes().save(source)
    window = MainWindow(source, demo=False)
    window.apply_settings(Settings())
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    ready(qtbot, window)
    first = window.tree.topLevelItem(0)
    assert first.childCount() == 2
    window.tree.setCurrentItem(first.child(0))
    assert window.split_button.isEnabled()
    original_region_ids = {r.id for r in window.artwork.regions}
    window.split_region()
    ready(qtbot, window)
    assert len(window.layers) == 3
    assert {r.id for r in window.artwork.regions} == original_region_ids
    window.dirty = False
    empty = tmp_path / "Rỗng.png"
    from PIL import Image
    Image.new("RGBA", (10, 10)).save(empty)
    window.open_source(empty)
    qtbot.waitUntil(lambda: window.message.objectName() == "error", timeout=10000)
    assert "PNG rỗng" in window.message.text()
    assert not window.export_button.isEnabled()
    window.dirty = False
    window.close()

