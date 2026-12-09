from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from threading import Event

import pyembroidery as emb
import pytest

from muitheu.lettering import TextSpec,glyph,layout_text
from muitheu.models import Cancelled,DigitizeError,Settings
from muitheu.productivity import (BatchRequest,ExportProfile,apply_colorway,apply_lettering,blank_artwork,
    format_fields,load_profiles,read_names_csv,run_batch,save_colorway,save_profiles,text_spec)
from muitheu.engines import generate_plan
from muitheu.export import export_bundle
from muitheu.project import load_project,save_project


def settings():return Settings(width_mm=100,engine='inkstitch',hoop_width_mm=130,hoop_height_mm=180,trim_jumps=True,lock_stitches=True,connector_policy='short')


def text_art(text='MINH 07'):
    return apply_lettering(blank_artwork(100,50),settings(),TextSpec(text=text))


def test_digitized_alphabet_keeps_satin_columns_and_closed_counter():
    for char in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789':
        regions,_,_=glyph('glacial_tiny',char)
        assert regions and all(r.geometry_px.is_valid for r in regions)
    zero=glyph('glacial_tiny','0')[0][0]
    assert zero.stitch_type=='satin' and len(zero.geometry_px.interiors)==1
    regions,_,_=layout_text(TextSpec(curve_deg=65))
    assert all(r.geometry_px.is_valid for r in regions)
    assert len({round(r.geometry_px.centroid.y,2) for r in regions})>5
    for region in regions:
        for path in region.run_paths or []:
            from math import hypot
            assert all(.001<hypot(b[0]-a[0],b[1]-a[1])<=1.85+1e-6 for a,b in zip(path,path[1:]))


def test_vietnamese_is_normalized_checked_and_not_silently_stripped():
    with pytest.raises(DigitizeError,match='thiếu ký tự'):layout_text(TextSpec(text='Đặng'))
    with pytest.raises(DigitizeError,match='khuyến nghị'):layout_text(TextSpec(text='Đặng',font_id='montecarlo',size_mm=6))
    regions,_,_=layout_text(TextSpec(text='Đặng Ánh',font_id='montecarlo',size_mm=35))
    assert regions and any(r.satin_paths for r in regions)
    with pytest.raises(DigitizeError):TextSpec(text='A\tB').validate()


def test_group_replacement_and_size_edits_do_not_accumulate_old_glyphs():
    artwork,cfg,_,group_id=text_art()
    before=len(artwork.regions);group=artwork.design_info['lettering'][0]
    edited,cfg,_,same=apply_lettering(artwork,cfg,TextSpec(text='AN'),group_id=group_id)
    assert same==group_id and len(edited.regions)<before and len(edited.design_info['lettering'])==1
    assert len(artwork.regions)==before
    assert edited.image.getbbox() is not None
    scaled=text_spec(edited,replace(cfg,width_mm=200),edited.design_info['lettering'][0])
    assert scaled.size_mm==12 and scaled.x_mm==10
    with pytest.raises(DigitizeError,match='vượt khổ'):apply_lettering(artwork,cfg,TextSpec(text='MINH',x_mm=95))


@pytest.fixture(scope='module')
def letter_plan():
    artwork,cfg,_,_=text_art()
    return generate_plan(artwork,cfg,layers=artwork.layers)


def test_lettering_survives_all_five_formats_and_project_v3(letter_plan,tmp_path):
    plan=letter_plan
    assert plan.stitch_count>500 and 'satin' in plan.engine_info['region_stitch_types'].values()
    path=tmp_path/'Chữ thêu.muitheu';save_project(path,plan.artwork,plan.settings,plan.layers)
    loaded,cfg=load_project(path)
    assert json.loads(path.read_text(encoding='utf-8'))['version']==3
    assert loaded.design_info==plan.artwork.design_info
    assert len(loaded.regions)==len(plan.artwork.regions)
    files=export_bundle(plan,tmp_path/'output',formats=('dst','pes','exp','jef','vp3'),stem_override='MINH-07')
    assert {p.stem for p in files if p.suffix[1:] in {'dst','pes','exp','jef','vp3'}}=={'MINH-07'}
    report=json.loads(next(p for p in files if p.name.endswith('_report.json')).read_text(encoding='utf-8'))
    assert len(report['readback'])==5 and all(r['coordinates_match'] for r in report['readback'].values())


def test_colorway_changes_only_thread_metadata_and_fabric(letter_plan,tmp_path):
    plan=letter_plan;layers=[replace(l,color='#c57928',code='Madeira 1234') for l in plan.layers]
    art,way=save_colorway(plan.artwork,layers,'Vàng trên xanh','#182e28')
    updated,used=apply_colorway(art,plan.layers,way)
    assert used[0].color=='#c57928' and used[0].code=='Madeira 1234'
    assert updated.design_info['fabric_color']=='#182e28'
    assert [r.geometry_px.wkb for r in updated.regions]==[r.geometry_px.wkb for r in plan.artwork.regions]
    copied=replace(plan,artwork=updated,layers=used)
    assert copied.commands is plan.commands
    files=export_bundle(copied,tmp_path/'colorway',formats=('pes','vp3'))
    for p in files:
        if p.suffix in ('.pes','.vp3'):assert emb.read(str(p)).threadlist[0].hex_color().lower()=='#c57928'


def test_editing_a_shared_letter_group_after_colorway_does_not_add_a_thread():
    artwork,cfg,_,first=text_art('MINH')
    artwork,cfg,_,second=apply_lettering(artwork,cfg,TextSpec(text='07',y_mm=20),target_layer_id=artwork.layers[0].id)
    assert len(artwork.layers)==1
    art,way=save_colorway(artwork,[replace(l,color='#c57928') for l in artwork.layers],'Cam')
    art,_=apply_colorway(art,art.layers,way)
    group=next(g for g in art.design_info['lettering'] if g['id']==second)
    spec=replace(text_spec(art,cfg,group),text='08')
    changed,cfg,_,_=apply_lettering(art,cfg,spec,group_id=second)
    assert len(changed.layers)==1 and changed.layers[0].color=='#c57928'
    group=next(g for g in art.design_info['lettering'] if g['id']==first)
    spec=replace(text_spec(art,cfg,group),color='#123456')
    separate,cfg,_,_=apply_lettering(art,cfg,spec,group_id=first)
    assert len(separate.layers)==2
    group2=next(g for g in separate.design_info['lettering'] if g['id']==second)
    assert next(l for l in separate.layers if l.id==group2['layer_id']).color=='#c57928'


def test_csv_utf8_bom_quoted_cells_and_safe_placeholders(tmp_path):
    path=tmp_path/'Tên.csv';path.write_text('name;number\n"Đặng, Ánh";07\n"Minh\nAnh";08\n',encoding='utf-8-sig')
    headers,rows=read_names_csv(path)
    assert headers==['name','number'] and rows[0]['name']=='Đặng, Ánh' and rows[1]['name']=='Minh\nAnh'
    assert format_fields('{name}-{number}',rows[0])=='Đặng, Ánh-07'
    for bad in ('{name.__class__}','{name[0]}','{name!r}','{name:>80}','{missing}'):
        with pytest.raises(DigitizeError):format_fields(bad,rows[0])
    path.write_text('name,name\nA,B\n',encoding='utf-8')
    with pytest.raises(DigitizeError):read_names_csv(path)


def test_local_export_profiles_roundtrip_and_corruption_is_reported(tmp_path):
    path=tmp_path/'profiles.json';profile=ExportProfile('Xưởng A',('pes','vp3'),'D:/Xưởng','{source}_{row}_{width}mm')
    save_profiles([profile],path);assert load_profiles(path)==[profile]
    for invalid in ([],[replace(profile,name=f'Xưởng {i}') for i in range(41)]):
        with pytest.raises(DigitizeError):save_profiles(invalid,path)
        assert load_profiles(path)==[profile]
    maximum=[replace(profile,name=f'Xưởng {i}',directory='D:/'+('ễ'*997)) for i in range(40)]
    save_profiles(maximum,path);assert load_profiles(path)==maximum
    assert path.stat().st_size>100000
    with pytest.raises(DigitizeError):ExportProfile(formats=('unknown',)).validate()
    path.write_text('{bad',encoding='utf-8')
    with pytest.raises(DigitizeError):load_profiles(path)
    assert path.read_text(encoding='utf-8')=='{bad'


def test_batch_csv_writes_successes_and_manifest_for_missing_vietnamese_glyph(tmp_path):
    artwork,cfg,_,group=text_art()
    request=BatchRequest(tmp_path/'batch',cfg,artwork,widths=[100],formats=('dst','pes'),
        naming='{row}_{name}_{width}mm',csv_rows=[{'name':'MINH','number':'07'},{'name':'JANE','number':'08'},{'name':'Đặng','number':'09'}],text_templates={group:'{name} {number}'})
    result=run_batch(request)
    assert [r['status'] for r in result['jobs']]==['ok','ok','error']
    assert 'thiếu ký tự' in result['jobs'][-1]['message']
    manifest=json.loads(Path(result['manifest']).read_text(encoding='utf-8'));assert manifest['completed']==2
    assert len(list(request.directory.rglob('*.pes')))==2
    for report in request.directory.rglob('*_report.json'):
        data=json.loads(report.read_text(encoding='utf-8'));assert all(r['coordinates_match'] for r in data['readback'].values())


def test_batch_multiple_sizes_colorways_and_duplicate_names_do_not_overwrite(tmp_path):
    artwork,cfg,_,_=text_art('AN')
    artwork,_=save_colorway(artwork,artwork.layers,'Xanh')
    artwork,_=save_colorway(artwork,[replace(l,color='#c57928') for l in artwork.layers],'Vàng')
    request=BatchRequest(tmp_path/'batch',cfg,artwork,widths=[80,100],formats=('pes',),naming='{source}_{width}_{colorway}',all_colorways=True)
    result=run_batch(request);assert len(result['jobs'])==4 and all(r['status']=='ok' for r in result['jobs'])
    duplicate=replace(request,directory=tmp_path/'duplicate',naming='same',overwrite=True)
    result=run_batch(duplicate)
    assert sum(r['status']=='ok' for r in result['jobs'])==1 and len(list(duplicate.directory.rglob('*.pes')))==1
    assert all('trùng' in r['message'] for r in result['jobs'][1:])


def test_batch_continues_bad_source_and_honors_cancellation(tmp_path):
    artwork,cfg,_,_=text_art('AN');source=tmp_path/'valid.muitheu';save_project(source,artwork,cfg,artwork.layers)
    request=BatchRequest(tmp_path/'output',cfg,sources=[tmp_path/'missing.muitheu',source],formats=('pes',))
    result=run_batch(request);assert [r['status'] for r in result['jobs']]==['error','ok']
    stop=Event();stop.set()
    with pytest.raises(Cancelled):run_batch(replace(request,directory=tmp_path/'cancel'),cancel=stop)
