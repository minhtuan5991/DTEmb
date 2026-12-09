from dataclasses import replace
import json

from PIL import Image
import pytest
from shapely.geometry import Point,box
from shapely.ops import unary_union

from muitheu.models import Artwork,Layer,Region,Settings,DigitizeError
from muitheu.object_engine import effective_shapes
from muitheu.engines import generate_plan
from muitheu.project import save_project,load_project
from muitheu.export import export_bundle


def sample():
    layers=[Layer('a','#285b4b','Dưới'),Layer('b','#eab04e','Trên')]
    regions=[Region('left','a',box(10,10,50,90)),Region('right','b',box(50,10,90,90))]
    art=Artwork(None,'Chồng mép',Image.new('RGBA',(100,100)),(100,100),(0,0,100,100),layers,regions,routing_version=2)
    return art,Settings(width_mm=40,colors=2,seam_overlap_mm=.2,min_area_mm2=0,connector_policy='short')


def test_underlap_follows_layer_order_and_preserves_exterior():
    art,cfg=sample();shapes,_=effective_shapes(art,cfg,art.layers)
    assert shapes['left'].bounds[2]==pytest.approx(20.2)
    assert shapes['right'].bounds[0]==20
    nominal=unary_union([box(4,4,20,36),box(20,4,36,36)])
    assert unary_union(list(shapes.values())).symmetric_difference(nominal).area<1e-8
    reverse,_=effective_shapes(art,cfg,list(reversed(art.layers)))
    assert reverse['right'].bounds[0]==pytest.approx(19.8) and reverse['left'].bounds[2]==20
    disabled,_=effective_shapes(art,cfg,[art.layers[0],replace(art.layers[1],enabled=False)])
    assert disabled['left'].bounds[2]==20
    art.regions[1].geometry_px=box(50,10,50.1,11)
    filtered,_=effective_shapes(art,replace(cfg,min_area_mm2=.08),art.layers)
    assert filtered['left'].bounds[2]==20


def test_transparent_holes_deliberate_gaps_and_corner_only_contacts_are_preserved():
    art,cfg=sample();art.regions[0].geometry_px=art.regions[0].geometry_px.difference(box(20,30,30,50))
    shapes,_=effective_shapes(art,cfg,art.layers)
    assert not shapes['left'].covers(Point(10,16))
    art.regions[1].geometry_px=box(50.2,10,90,90)
    gap,_=effective_shapes(art,cfg,art.layers);assert gap['left'].bounds[2]==20
    art.regions[1].geometry_px=box(50,90,90,99)
    corner,_=effective_shapes(art,cfg,art.layers);assert corner['left'].bounds[2]==20


@pytest.mark.parametrize('engine',['native','inkstitch','zigzag'])
def test_exported_needles_really_extend_under_the_later_region(engine,tmp_path):
    art,cfg=sample();cfg=replace(cfg,engine=engine)
    plan=generate_plan(art,cfg)
    lower=[c for c in plan.commands if c.kind=='stitch' and c.region_id=='left']
    upper=[c for c in plan.commands if c.kind=='stitch' and c.region_id=='right']
    assert .05<max(c.x for c in lower)<=.3
    assert min(c.x for c in upper)>=-.05
    assert plan.engine_info['seam_overlap_mm']==.2
    assert art.regions[0].geometry_px.bounds[2]==50  # original vector remains editable
    files=export_bundle(plan,tmp_path,formats=('dst','pes','exp','jef','vp3'),overwrite=True)
    report=json.loads(next(p for p in files if p.name.endswith('_report.json')).read_text(encoding='utf-8'))
    assert len(report['readback'])==5 and all(v['coordinates_match'] for v in report['readback'].values())
    assert report['settings']['seam_overlap_mm']==.2


def test_setting_roundtrips_and_existing_projects_keep_saved_needles(tmp_path):
    art,cfg=sample();path=tmp_path/'test.muitheu';save_project(path,art,cfg,art.layers)
    _,loaded=load_project(path);assert loaded.seam_overlap_mm==.2
    assert json.loads(path.read_text(encoding='utf-8'))['version']==4
    data=json.loads(path.read_text(encoding='utf-8'));data['settings'].pop('seam_overlap_mm')
    path.write_text(json.dumps(data),encoding='utf-8');_,legacy=load_project(path)
    assert legacy.seam_overlap_mm==0
    save_project(path,art,legacy,art.layers);saved=json.loads(path.read_text(encoding='utf-8'))
    assert saved['version']==3 and 'seam_overlap_mm' not in saved['settings']
    for bad in (-.1,1.1,float('nan'),True):
        with pytest.raises(DigitizeError):replace(cfg,seam_overlap_mm=bad).validate()
