from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent,QPoint,QPointF,Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from muitheu import APP_TITLE
from muitheu.engines import generate_plan
from muitheu.export import export_bundle,output_stem
from muitheu.lettering import TextSpec
from muitheu.models import Settings
from muitheu.productivity import apply_lettering,blank_artwork,text_spec
from muitheu.project import save_project
from muitheu.selection import selection_bounds,translate_selection
from muitheu.theme import configure_app
from muitheu.ui import MainWindow,ExportDialog


@pytest.fixture(scope='module')
def document():
    cfg=Settings(width_mm=100,engine='inkstitch',hoop_width_mm=130,hoop_height_mm=180)
    art,cfg,_,_=apply_lettering(blank_artwork(100,50),cfg,TextSpec(text='MINH'))
    art,cfg,_,_=apply_lettering(art,cfg,TextSpec(text='07',x_mm=45,y_mm=25))
    return art,cfg


@pytest.fixture
def window(qtbot,tmp_path,document):
    configure_app(QApplication.instance());art,cfg=document
    path=tmp_path/'Tên.muitheu';save_project(path,art,cfg,art.layers)
    window=MainWindow(path,demo=False);qtbot.addWidget(window,before_close_func=lambda w:setattr(w,'dirty',False))
    window.show();qtbot.waitUntil(lambda:window.plan is not None,timeout=60000)
    return window


def drag(qtbot,widget,start,end,modifier=Qt.KeyboardModifier.ControlModifier):
    qtbot.mousePress(widget,Qt.MouseButton.LeftButton,modifier,start)
    event=QMouseEvent(QEvent.Type.MouseMove,QPointF(end),QPointF(widget.mapToGlobal(end)),Qt.MouseButton.NoButton,Qt.MouseButton.LeftButton,modifier)
    QApplication.sendEvent(widget,event)
    qtbot.mouseRelease(widget,Qt.MouseButton.LeftButton,modifier,end)


def group_center(canvas,art):
    ids=art.design_info['lettering'][0]['region_ids'];regions=[r for r in art.regions if r.id in ids]
    x0,y0,x1,y1=selection_bounds(regions)
    return canvas.to_screen(((x0+x1)/2,(y0+y1)/2)).toPoint(),ids


def test_group_move_preserves_other_text_and_updates_scaled_edit_anchor(document):
    art,cfg=document;group=art.design_info['lettering'][0];other=set(art.design_info['lettering'][1]['region_ids'])
    before={r.id:r.geometry_px.wkb for r in art.regions}
    moved,ids=translate_selection(art,[group['region_ids'][0]],40,30)
    assert set(ids)==set(group['region_ids'])
    assert all(r.geometry_px.wkb==before[r.id] for r in moved.regions if r.id in other)
    spec=text_spec(moved,replace(cfg,width_mm=200),moved.design_info['lettering'][0])
    assert spec.x_mm==pytest.approx(18) and spec.y_mm==pytest.approx(16)
    original=text_spec(art,cfg,group)
    assert original.x_mm==5 and original.y_mm==5
    assert moved.image.tobytes()!=art.image.tobytes()


def test_ctrl_select_and_drag_text_works_in_pan_and_undo_is_one_step(qtbot,window):
    canvas=window.canvas;assert canvas.tool=='pan'
    point,ids=group_center(canvas,window.artwork);before=deepcopy(window.artwork)
    drag(qtbot,canvas,point,point+QPoint(42,24))
    assert set(canvas.selected_ids)==set(ids)
    assert window.undo_stack.count()==1
    group=window.artwork.design_info['lettering'][0]
    assert group['spec']['x_mm']>5 and group['spec']['y_mm']>5
    assert any(a.geometry_px.wkb!=b.geometry_px.wkb for a,b in zip(before.regions,window.artwork.regions))
    window.undo_stack.undo();assert window.artwork.design_info==before.design_info
    window.undo_stack.redo();assert window.artwork.design_info['lettering'][0]['spec']['x_mm']>5


def test_ctrl_click_does_not_move_and_selected_group_drags_without_ctrl(qtbot,window):
    point,ids=group_center(window.canvas,window.artwork);before=window.artwork.design_info['lettering'][0]['spec']['x_mm']
    qtbot.mouseClick(window.canvas,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.ControlModifier,point)
    assert set(window.canvas.selected_ids)==set(ids) and window.undo_stack.count()==0
    drag(qtbot,window.canvas,point,point+QPoint(35,0),Qt.KeyboardModifier.NoModifier)
    assert window.artwork.design_info['lettering'][0]['spec']['x_mm']>before
    assert window.undo_stack.count()==1


def test_ctrl_selection_from_compare_switches_to_editable_cad(qtbot,window):
    window.set_mode('compare');QApplication.processEvents()
    point,ids=group_center(window.canvas,window.artwork)
    qtbot.mouseClick(window.canvas,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.ControlModifier,point)
    assert window.canvas.mode=='cad' and set(window.canvas.selected_ids)==set(ids)
    assert window.undo_stack.count()==0


def test_ctrl_select_regular_region_and_escape_cancels_uncommitted_drag(qtbot,window):
    from muitheu.object_ops import translate_region
    # A generic region need not be a font glyph to use the shortcut in pan mode.
    art=replace(window.artwork,design_info={});window.artwork=art;window.editor_document()
    region=art.regions[0];point=window.canvas.to_screen(region.geometry_px.representative_point().coords[0]).toPoint()
    qtbot.mouseClick(window.canvas,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.ControlModifier,point)
    assert window.canvas.selected_ids==[region.id]
    before=region.geometry_px.wkb
    qtbot.mousePress(window.canvas,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,point)
    end=point+QPoint(35,20)
    QApplication.sendEvent(window.canvas,QMouseEvent(QEvent.Type.MouseMove,QPointF(end),QPointF(window.canvas.mapToGlobal(end)),Qt.MouseButton.NoButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
    qtbot.keyClick(window.canvas,Qt.Key.Key_Escape)
    qtbot.mouseRelease(window.canvas,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier,end)
    assert window.artwork.regions[0].geometry_px.wkb==before and window.undo_stack.count()==0


def test_preflight_navigation_can_edit_and_escape_clears_marker(qtbot,window):
    region=window.artwork.regions[0]
    from shapely.geometry import Point
    font_issue=next(issue for issue in window.plan.preflight if issue.code=='font-thread')
    font_region=next(r for r in window.artwork.regions if r.id==font_issue.region_id)
    factor=window.settings().width_mm/window.artwork.image.width
    point=Point((font_issue.x_mm+window.settings().width_mm/2)/factor,(font_issue.y_mm+window.artwork.height_mm(window.settings().width_mm)/2)/factor)
    assert font_region.geometry_px.buffer(1e-7).covers(point)
    issue=SimpleNamespace(region_id=region.id,x_mm=-40,y_mm=-20,title='Nhiều mũi ngắn')
    window.locate_issue(issue)
    assert window.canvas.tool=='select' and window.canvas.issue_point==(-40,-20)
    assert window.issue_bar.isVisible() and window.selected_region().id==region.id
    qtbot.mouseClick(window.issue_bar.findChildren(type(window.properties_button))[-1],Qt.MouseButton.LeftButton)
    assert window.canvas.issue_point is None and not window.issue_bar.isVisible()
    window.locate_issue(issue);window.canvas.setFocus()
    qtbot.keyClick(window.canvas,Qt.Key.Key_Escape)
    assert window.canvas.issue_point is None and not window.canvas.selected_ids


def test_pending_preview_is_kept_and_metadata_change_reuses_commands(qtbot,window,monkeypatch):
    old=window.plan;preview=window.canvas.preview.cacheKey()
    def unexpected(*args,**kwargs):raise AssertionError('Thread name must not regenerate stitches')
    monkeypatch.setattr('muitheu.ui.generate_plan',unexpected)
    window.layers[0].name='Chỉ mới';window.changed()
    assert window.plan is None and window.canvas.plan is old and window.canvas.pending and window.canvas.stale
    assert window.canvas.preview.cacheKey()==preview and not window.export_button.isEnabled()
    qtbot.waitUntil(lambda:window.plan is not None,timeout=20000)
    assert window.plan.commands is old.commands and window.plan.engine_info['reused_commands']
    assert not window.canvas.stale and window.plan.layers[0].name=='Chỉ mới'


def test_letter_preview_drag_updates_fields_and_rebuilds_actual_preview(qtbot,document):
    from muitheu.product_ui import LetteringDialog
    art,cfg=document;dialog=LetteringDialog(art,cfg,art.design_info['lettering'][0])
    qtbot.addWidget(dialog);dialog.show()
    qtbot.waitUntil(lambda:dialog.apply_button.isEnabled(),timeout=60000)
    point=dialog.preview_label.group_rect().center().toPoint()
    drag(qtbot,dialog.preview_label,point,point+QPoint(25,18))
    assert dialog.x.value()>5 and dialog.y.value()>5 and not dialog.apply_button.isEnabled()
    qtbot.waitUntil(lambda:dialog.apply_button.isEnabled(),timeout=60000)
    assert dialog.preview_label.placement is not None
    dialog.apply();spec=dialog.result_data[0].design_info['lettering'][0]['spec']
    assert spec['x_mm']==dialog.x.value() and spec['y_mm']==dialog.y.value()


def test_app_identity_and_each_export_set_has_own_folder(qtbot,window,tmp_path):
    assert window.windowTitle().startswith(APP_TITLE)
    dialog=ExportDialog(window.plan);dialog.path.setText(str(tmp_path));assert output_stem(window.plan) in dialog.folder_hint.text()
    qtbot.addWidget(dialog);dialog.resize(500,480);dialog.show();QApplication.processEvents()
    assert dialog.confirm.isVisible() and dialog.rect().contains(dialog.confirm.mapTo(dialog,QPoint(0,0)))
    bottom=dialog.confirm.mapTo(dialog,dialog.confirm.rect().bottomRight())
    assert dialog.rect().contains(bottom)
    old_position=dialog.confirm.mapTo(dialog,QPoint(0,0))
    dialog.content_scroll.verticalScrollBar().setValue(dialog.content_scroll.verticalScrollBar().maximum())
    QApplication.processEvents();assert dialog.confirm.mapTo(dialog,QPoint(0,0))==old_position
    destination=tmp_path/'exports';files=export_bundle(window.plan,destination,formats=('pes','vp3'))
    expected=destination/output_stem(window.plan)
    assert set(p.parent for p in files)=={expected}
    assert list(destination.iterdir())==[expected] and len(list(expected.iterdir()))==6
    assert all(p.is_file() for p in files)
