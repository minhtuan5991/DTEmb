from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication

from muitheu.engines import generate_plan
from muitheu.lettering import TextSpec
from muitheu.models import Settings
from muitheu.productivity import apply_lettering,blank_artwork
from muitheu.product_ui import LetteringDialog,ColorwaysDialog,BatchDialog
from muitheu.project import save_project
from muitheu.theme import configure_app
from muitheu.ui import MainWindow


@pytest.fixture
def text_document():
    art=blank_artwork(100,50);cfg=Settings(width_mm=100,engine='inkstitch',hoop_width_mm=130,hoop_height_mm=180)
    art,cfg,_,_=apply_lettering(art,cfg,TextSpec(text='MINH 07'))
    return art,cfg


def test_lettering_dialog_generates_actual_stitches_and_preserves_missing_glyph_feedback(qtbot,text_document):
    configure_app(QApplication.instance());art,cfg=text_document
    dialog=LetteringDialog(art,cfg,art.design_info['lettering'][0]);qtbot.addWidget(dialog);dialog.show()
    qtbot.waitUntil(lambda:dialog.apply_button.isEnabled() and 'mũi' in dialog.status.text(),timeout=30000)
    assert not dialog.preview_image.isNull()
    dialog.text.setPlainText('Đặng')
    qtbot.waitUntil(lambda:'thiếu ký tự' in dialog.status.text(),timeout=10000)
    assert not dialog.apply_button.isEnabled()
    dialog.text.setPlainText('JANE 08')
    qtbot.waitUntil(lambda:dialog.apply_button.isEnabled(),timeout=30000)
    dialog.apply();assert dialog.result_data is not None
    assert dialog.result_data[0].design_info['lettering'][0]['spec']['text']=='JANE 08'


def test_colorways_dialog_preview_is_from_same_commands_and_saved_in_result(qtbot,text_document):
    art,cfg=text_document;plan=generate_plan(art,cfg)
    dialog=ColorwaysDialog(art,art.layers,plan);qtbot.addWidget(dialog);dialog.show()
    dialog.layers[0]=replace(dialog.layers[0],color='#c57928');dialog.name.setText('Vàng');dialog.fabric='#182e28';dialog.save_way()
    dialog.render_draft();qtbot.waitUntil(lambda:hasattr(dialog,'preview_image'),timeout=10000)
    assert 'Giữ nguyên' in dialog.status.text()
    dialog.apply();new,layers=dialog.result_data
    assert layers[0].color=='#c57928' and new.design_info['colorways'][0]['name']=='Vàng'
    assert new.design_info['fabric_color']=='#182e28' and plan.commands


def test_batch_dialog_profiles_csv_and_widths_are_explicit(qtbot,text_document,tmp_path,monkeypatch):
    import muitheu.productivity as core
    monkeypatch.setattr(core,'profiles_path',lambda:tmp_path/'profiles.json')
    art,cfg=text_document;dialog=BatchDialog(art,cfg);qtbot.addWidget(dialog);dialog.show()
    dialog.path.setText(str(tmp_path/'export'));dialog.widths.setText('80, 100');dialog.profile_name.setText('Xưởng A');dialog.save_profile()
    assert (tmp_path/'profiles.json').exists()
    dialog.csv_rows=[{'name':'MINH','number':'07'}];dialog.naming.setText('{row}_{name}_{width}mm');dialog.apply()
    assert dialog.result_data.widths==[80,100] and dialog.result_data.text_templates
    assert dialog.result_data.directory==tmp_path/'export'


def test_group_insert_undo_and_v3_reload_keep_source_image_and_original_objects(qtbot,text_document,tmp_path):
    art,cfg=text_document;path=tmp_path/'letters.muitheu';save_project(path,art,cfg,art.layers)
    window=MainWindow(path,demo=False);qtbot.addWidget(window,before_close_func=lambda w:setattr(w,'dirty',False));window.show()
    qtbot.waitUntil(lambda:window.plan is not None,timeout=30000)
    before=window.artwork.image.tobytes();count=len(window.artwork.regions)
    current=replace(window.artwork,layers=window.layers)
    updated,settings,_,_=apply_lettering(current,window.settings(),TextSpec(text='08',y_mm=20))
    window.commit_product_document(updated,settings,'Thêm nhóm số')
    assert len(window.artwork.design_info['lettering'])==2 and len(window.artwork.regions)>count
    after=window.artwork.image.tobytes();assert after!=before
    window.undo_stack.undo();assert len(window.artwork.design_info['lettering'])==1 and window.artwork.image.tobytes()==before
    window.undo_stack.redo();assert len(window.artwork.design_info['lettering'])==2 and window.artwork.image.tobytes()==after
