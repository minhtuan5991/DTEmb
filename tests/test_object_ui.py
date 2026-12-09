from dataclasses import replace

from PySide6.QtCore import QPoint,Qt
from PySide6.QtWidgets import QApplication
import pytest
from PIL import Image
from shapely.geometry import box

from muitheu.models import Artwork,Layer,Region,RegionStyle,Settings
from muitheu.object_ops import nodes_from_geometry
from muitheu.project import save_project,load_project
from muitheu.theme import configure_app
from muitheu.ui import MainWindow


@pytest.fixture
def editor(qtbot,tmp_path):
    configure_app(QApplication.instance())
    regions=[Region("one","a",box(5,5,45,95)),Region("two","a",box(55,5,95,95))]
    layers=[Layer("a","#285b4b","Xanh")]
    source=Artwork(None,"Hai vùng",Image.new("RGBA",(100,100),"white"),(100,100),(0,0,100,100),layers,regions,routing_version=2)
    path=tmp_path/"source.muitheu";save_project(path,source,Settings(width_mm=40),layers)
    window=MainWindow(path,demo=False)
    qtbot.addWidget(window,before_close_func=lambda w:setattr(w,"dirty",False));window.show()
    qtbot.waitUntil(lambda:window.plan is not None,timeout=15000)
    window.canvas.set_selection(["one"]);window.editor_select_regions(["one"])
    yield window


def test_undo_redo_survive_rebuild_geometry_color_and_settings(qtbot,editor):
    w=editor;r=w.selected_region();original=r.geometry_px
    w.commit_region(replace(r,geometry_px=box(8,8,48,92)),"Di chuyển vùng")
    assert w.undo_stack.canUndo() and w.artwork.geometry_edited
    w.undo_stack.undo()
    assert w.selected_region().geometry_px.equals(original) and not w.artwork.geometry_edited
    w.undo_stack.redo();assert w.selected_region().geometry_px.bounds==(8,8,48,92)
    qtbot.waitUntil(lambda:w.plan is not None,timeout=15000)
    w.layers[0].color="#c57928";w.changed();w.width_spin.setValue(42)
    assert w.settings().width_mm==42
    w.undo_stack.undo();assert w.settings().width_mm==40 and w.layers[0].color=="#c57928"
    w.undo_stack.undo();assert w.layers[0].color=="#285b4b"
    w.undo_stack.redo();assert w.layers[0].color=="#c57928"


def test_properties_apply_inheritance_and_error_recovery_keep_edits(qtbot,editor,tmp_path):
    w=editor;w.show_object_properties();dialog=w.properties_dialog
    dialog.inherit["row_spacing_mm"].setChecked(True);dialog.controls["row_spacing_mm"].setValue(.5)
    dialog.underlay.setCurrentIndex(dialog.underlay.findData("edge_tatami"));dialog.apply()
    assert w.selected_region().style.row_spacing_mm==.5
    qtbot.waitUntil(lambda:w.plan is not None,timeout=15000)
    before=w.plan.stitch_count
    w.hoop_combo.setCurrentIndex(0)
    w.width_spin.setValue(150)
    qtbot.waitUntil(lambda:w.message.objectName()=="error",timeout=15000)
    assert w.save_button.isEnabled() and w.undo_stack.canUndo()
    w.width_spin.setValue(40)
    qtbot.waitUntil(lambda:w.plan is not None,timeout=15000)
    assert w.plan.stitch_count==before and w.selected_region().style.underlay_mode=="edge_tatami"
    w.project_path=tmp_path/"edited.muitheu";assert w.save()
    loaded,_=load_project(w.project_path);assert loaded.regions[0].style==w.artwork.regions[0].style


def test_canvas_selection_node_keyboard_and_cut_hole_are_transactions(qtbot,editor):
    w=editor;canvas=w.canvas
    w.edit_tool_combo.setCurrentIndex(w.edit_tool_combo.findData("select"))
    p=canvas.to_screen((70,50)).toPoint();qtbot.mouseClick(canvas,Qt.MouseButton.LeftButton,pos=p)
    assert w.selected_region().id=="two" and canvas.selected_ids==["two"]
    w.edit_tool_combo.setCurrentIndex(w.edit_tool_combo.findData("nodes"))
    data=canvas._ensure_nodes();canvas._node=("node",0,0,0)
    point=canvas.selected_node_point()
    qtbot.keyClick(canvas,Qt.Key.Key_Left)
    first=canvas.selected_node_point();assert first[0]<point[0]
    qtbot.keyClick(canvas,Qt.Key.Key_Left)
    assert canvas.selected_node_point()[0]<first[0]
    w.undo_stack.undo();w.undo_stack.undo()
    w.editor_operation("hole",[(65,35),(85,35),(85,65),(65,65)])
    assert len(w.selected_region().geometry_px.interiors)==1
    w.editor_operation("fill_hole",(75,50));assert not w.selected_region().geometry_px.interiors
    w.editor_operation("knife",[(50,50),(100,50)])
    assert len(w.artwork.regions)==3
    w.undo_stack.undo();assert len(w.artwork.regions)==2


def test_properties_and_editor_fit_compact_workspace(qtbot,editor):
    w=editor;w.resize(1024,740);qtbot.wait(150)
    assert w.canvas.width()>=360
    for widget in (w.edit_tool_combo,w.undo_button,w.redo_button,w.object_menu_button):
        assert widget.geometry().right()<w.editor_bar.width()
    w.show_object_properties();qtbot.wait(80)
    dialog=w.properties_dialog
    for tab in range(dialog.tabs.count()):
        dialog.tabs.setCurrentIndex(tab);qtbot.wait(30)
        assert dialog.tabs.widget(tab).horizontalScrollBar().maximum()==0
