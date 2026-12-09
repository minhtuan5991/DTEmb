from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from muitheu.models import Settings
from muitheu.project import load_project
from muitheu.samples import holes
from muitheu.theme import configure_app
from muitheu.ui import MainWindow


def ready(qtbot, window):
    qtbot.waitUntil(window.export_button.isEnabled, timeout=45000)


def set_data(combo, value):
    combo.setCurrentIndex(combo.findData(value))


@pytest.fixture
def window(qtbot, tmp_path):
    configure_app(QApplication.instance())
    source = tmp_path/"Vùng kiểm tra.png"; holes().save(source)
    current = MainWindow(source, demo=False)
    current.apply_settings(Settings(colors=2))
    qtbot.addWidget(current, before_close_func=lambda w: setattr(w,"dirty",False))
    current.show(); ready(qtbot,current)
    return current


def select_region(window):
    parent = window.tree.topLevelItem(0); parent.setExpanded(True)
    window.tree.setCurrentItem(parent.child(0))
    return window.selected_region()


def test_error_restore_resets_stale_preview_and_playback_then_recovers(qtbot, window):
    old = window.plan
    window.playback_slider.setValue(5)
    set_data(window.stitch_mode_combo,"run")
    assert window.plan is None and window.playback_slider.maximum() == 0
    assert window.playback_count.text() == "0 / 0 mũi"
    qtbot.waitUntil(lambda:window.message.objectName()=="error",timeout=10000)
    assert window.retry_button.isVisible()
    assert not window.play_button.isEnabled() and not window.export_button.isEnabled()
    set_data(window.stitch_mode_combo,"tatami")
    ready(qtbot,window)
    assert window.plan.stitch_count == old.stitch_count
    assert window.canvas.plan is window.plan and window.play_button.isEnabled()
    assert not window.retry_button.isVisible()


def test_native_region_tatami_compensation_and_restore_preserve_angle_and_color(qtbot,window):
    select_region(window)
    window.region_custom_angle.setChecked(True); window.region_angle.setValue(60)
    set_data(window.region_mode_combo,"tatami")
    window.pull_spin.setValue(.2)
    ready(qtbot,window)
    assert window.pull_spin.isEnabled() and window.plan.settings.pull_compensation_mm == .2
    assert window.selected_region().angle_deg == 60
    assert window.selected_region().stitch_type == "tatami"
    colors = [layer.color for layer in window.layers]
    set_data(window.region_mode_combo,"satin")
    qtbot.waitUntil(lambda:window.message.objectName()=="error",timeout=10000)
    assert window.restore_tatami_button.isVisible()
    window.restore_tatami_button.click(); ready(qtbot,window)
    assert window.selected_region().stitch_type == "inherit"
    assert window.selected_region().angle_deg == 60
    assert [layer.color for layer in window.layers] == colors


def test_retry_reads_same_failed_file_again_without_restarting_app(qtbot,window,tmp_path):
    source = tmp_path/"Sửa rồi thử lại.svg"; source.write_text("<svg broken>")
    window.dirty=False; window.open_source(source)
    qtbot.waitUntil(lambda:window.message.objectName()=="error",timeout=10000)
    assert window.pending_source == source and window.retry_button.isVisible()
    source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="32mm" height="20mm" viewBox="0 0 32 20">'
                      '<rect width="32" height="20" fill="#eb9b38"/></svg>')
    window.retry_button.click(); ready(qtbot,window)
    assert window.plan.settings.width_mm == 32
    assert len(window.layers)==1 and not window.colors_spin.isEnabled()
    assert not window.resegment_button.isEnabled()
    assert window.pending_source is None


def test_default_inkstitch_pdf_page_and_region_angle_roundtrip(qtbot,tmp_path):
    source = tmp_path/"Hai trang vector.pdf"
    c=Canvas(str(source),pagesize=(40*mm,30*mm))
    c.setFillColorRGB(1,0,0); c.rect(0,0,40*mm,30*mm,fill=1,stroke=0); c.showPage()
    c.setFillColorRGB(0,0,1); c.rect(0,0,25*mm,15*mm,fill=1,stroke=0); c.save()
    window=MainWindow(demo=False)
    qtbot.addWidget(window,before_close_func=lambda w:setattr(w,"dirty",False))
    assert window.settings().engine == "inkstitch"
    assert window.settings().underlay and window.settings().lock_stitches and window.settings().connector_policy == "short"
    window.open_source(source,pdf_page=1); window.show(); ready(qtbot,window)
    assert window.plan.engine_info["id"]=="inkstitch"
    assert window.settings().width_mm==25
    assert "trang 2/2" in window.source_meta.text()
    assert window.layers[0].color=="#0000ff"
    region = select_region(window); region_id = region.id
    old_plan=window.plan
    window.region_custom_angle.setChecked(True); window.region_angle.setValue(-45)
    assert old_plan.artwork.regions[0].angle_deg is None
    ready(qtbot,window)
    assert window.plan.engine_info["region_angles"][region_id] == -45
    window.project_path=tmp_path/"PDF có góc.muitheu"; assert window.save()
    art,options=load_project(window.project_path)
    assert art.vector_info["source_page"]==2 and art.regions[0].angle_deg==-45
    assert options.engine=="inkstitch" and options.width_mm==25
