from dataclasses import replace
from math import hypot
import json

import pytest
from PIL import Image
from shapely.geometry import LineString,Point,box
from shapely import affinity

from muitheu.effects import BlendSpec,blend_rows,create_blend,prepare_effects,remove_blend
from muitheu.engines import generate_plan
from muitheu.export import export_bundle
from muitheu.models import Artwork,DigitizeError,Layer,Region,RegionStyle,Settings


def source():
    r=Region('base','a',box(5,5,95,95).difference(box(35,35,65,65)),angle_deg=0,
             style=RegionStyle(underlay_mode='edge'),entry_px=(5,5),exit_px=(95,95))
    a=Artwork(None,'Phối hai màu',Image.new('RGBA',(100,100)),(100,100),(0,0,100,100),[Layer('a','#285b4b','Xanh')],[r],routing_version=2)
    cfg=Settings(engine='inkstitch',width_mm=40,hoop_width_mm=100,hoop_height_mm=100,trim_jumps=True,connector_policy='short')
    return a,cfg


def test_blend_assigns_each_row_once_and_preserves_holes():
    shape=box(0,0,40,40).difference(box(15,15,25,25))
    paths,counts=blend_rows(shape,0,.4,3)
    assert all(paths) and sum(counts)>80
    ysets=[]
    for color in paths:
        horizontal=set()
        for path in color:
            for a,b in zip(path,path[1:]):
                assert shape.buffer(.045).covers(LineString([a,b]))
                assert hypot(b[0]-a[0],b[1]-a[1])<3.01
                if abs(a[1]-b[1])<1e-7 and abs(a[0]-b[0])>.2:horizontal.add(round(a[1],5))
        ysets.append(horizontal)
    assert not ysets[0].intersection(ysets[1])
    assert min(ysets[0])<min(ysets[1]) and max(ysets[1])>max(ysets[0])


def test_blend_size_regeneration_and_restore_keep_source_properties():
    a,cfg=source();original=a.regions[0]
    effect,opts,key=create_blend(a,cfg,'base','#eb9b38',BlendSpec(underlay=True))
    group=effect.design_info['blend_groups'][0]
    assert len(effect.layers)==2 and len(effect.regions)==2
    large=prepare_effects(effect,replace(opts,width_mm=80))
    one=next(r for r in effect.regions if r.id==group['region_ids'][0]);two=next(r for r in large.regions if r.id==one.id)
    assert sum(len(p) for p in two.run_paths)>sum(len(p) for p in one.run_paths)*1.5
    restored,opts=remove_blend(effect,opts,key)
    assert len(restored.regions)==len(restored.layers)==1
    r=restored.regions[0]
    assert r.geometry_px.wkb==original.geometry_px.wkb and r.style==original.style
    assert r.entry_px==original.entry_px and r.exit_px==original.exit_px
    with pytest.raises(DigitizeError):create_blend(a,cfg,'base','#285b4b')


def test_blend_actual_needles_combined_coverage_underlay_and_all_formats(tmp_path):
    a,cfg=source();effect,cfg,key=create_blend(a,cfg,'base','#eb9b38',BlendSpec(underlay=True))
    plan=generate_plan(effect,cfg,layers=effect.layers)
    assert len(plan.layers)==2 and plan.color_changes==1
    assert any(c.phase=='underlay' for c in plan.commands if c.kind=='stitch')
    assert not any(i.code=='coverage' for i in plan.preflight)
    allowed=affinity.translate(affinity.scale(a.regions[0].geometry_px,.4,.4,origin=(0,0)),-20,-20).buffer(.15)
    previous=(0,0)
    for c in plan.commands:
        point=c.x,c.y
        if c.kind=='stitch' and point!=previous:assert allowed.covers(LineString([previous,point]))
        previous=point
    files=export_bundle(plan,tmp_path,formats=('dst','pes','exp','jef','vp3'))
    report=json.loads(next(p for p in files if p.name.endswith('_report.json')).read_text(encoding='utf-8'))
    assert report['design_info']['blend_groups'][0]['algorithm']=='row-diffusion-v1'
    assert len(report['readback'])==5 and all(r['coordinates_match'] for r in report['readback'].values())


def test_blend_dialog_preview_uses_real_plan_and_can_restore(qtbot):
    from muitheu.effects_ui import BlendDialog
    a,cfg=source();dialog=BlendDialog(a,cfg,'base');qtbot.addWidget(dialog);dialog.show()
    qtbot.waitUntil(lambda:dialog.apply_button.isEnabled(),timeout=30000)
    assert 'mũi' in dialog.status.text() and not dialog.preview_image.isNull()
    dialog.apply();assert dialog.result_data is not None
