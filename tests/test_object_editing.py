from dataclasses import replace
from math import hypot
import json

from PIL import Image
import pytest
import pyembroidery as emb
from shapely import affinity
from shapely.geometry import LineString,Point,Polygon,box

from muitheu.models import Artwork,Command,DigitizeError,Layer,Region,RegionStyle,Settings,StitchPlan
from muitheu.engines import generate_plan
from muitheu.object_ops import (add_hole,automatic_rails,fill_hole,geometry_from_nodes,merge_regions,
    moved_node,nodes_from_geometry,satin_geometry,split_region,toggle_curve,translate_region)
from muitheu.object_engine import effective_shapes,ordered_regions,safe_path,underlay_paths
from muitheu.project import load_project,save_project
from muitheu.export import export_bundle
from muitheu.preflight import inspect_plan


def art(regions,layers=None):
    return Artwork(None,"Chỉnh đối tượng",Image.new("RGBA",(100,100)),(100,100),(0,0,100,100),
                   layers or [Layer("a","#285b4b","Xanh")],regions,routing_version=2)


def options(**kw):return Settings(width_mm=40,colors=1,engine="native",connector_policy="short",**kw)


def segments(plan):
    previous=(0,0)
    for c in plan.commands:
        point=c.x,c.y
        if c.kind=="stitch" and point!=previous:yield c,LineString([previous,point])
        previous=point


def test_geometry_transactions_preserve_holes_curves_and_object_metadata():
    region=Region("r","a",box(5,5,95,95),entry_px=(5,20),exit_px=(95,80))
    punched=add_hole(region,[(35,35),(65,35),(65,65),(35,65)])
    assert len(punched.geometry_px.interiors)==1
    assert fill_hole(punched,(50,50)).geometry_px.equals(region.geometry_px)
    pieces=split_region(punched,[(0,50),(100,50)])
    assert len(pieces)==2 and sum(r.geometry_px.area for r in pieces)==punched.geometry_px.area
    assert len({r.id for r in pieces})==2
    merged=merge_regions(pieces)
    assert merged.geometry_px.equals(punched.geometry_px)
    nodes=nodes_from_geometry(region.geometry_px)
    changed=moved_node(nodes,0,0,(90,8))
    assert geometry_from_nodes(changed).is_valid
    curved=toggle_curve(changed,0,0)
    assert len(geometry_from_nodes(curved).exterior.coords)>5
    moved=translate_region(replace(region,curves=curved),2,3)
    assert moved.entry_px==(7,23) and moved.curves[0][0][:2]==[92,11]
    with pytest.raises(DigitizeError):add_hole(region,[(0,0),(20,0),(20,20)])
    with pytest.raises(DigitizeError):split_region(region,[(10,10),(20,20)])
    with pytest.raises(DigitizeError):geometry_from_nodes([[[0,0,0,0,0,0],[10,10,10,10,10,10],[0,10,0,10,0,10],[10,0,10,0,10,0]]])


def test_project_v2_roundtrip_keeps_editable_satin_and_old_projects_default_to_inherit(tmp_path):
    rails=[[(10,10),(20,40),(10,90)],[(25,10),(35,40),(25,90)]]
    region=Region("r","a",satin_geometry(rails),stitch_type="satin",angle_deg=31,
        style=RegionStyle(satin_spacing_mm=.3,compensation_left_mm=.1,underlay_mode="edge_zigzag",trim_jumps=True),
        entry_px=(10,10),exit_px=(25,90),satin_rails=rails,satin_rungs=[[(20,40),(35,40)]])
    source=art([region]);source.geometry_edited=True
    path=tmp_path/"edit.muitheu";save_project(path,source,options(optimize_connections=True),source.layers)
    loaded,cfg=load_project(path);r=loaded.regions[0]
    assert cfg.optimize_connections and loaded.geometry_edited
    assert r.style==region.style and r.satin_rails==json.loads(json.dumps(rails)) and r.satin_rungs==json.loads(json.dumps(region.satin_rungs))
    assert tuple(r.entry_px)==region.entry_px and tuple(r.exit_px)==region.exit_px
    legacy,_=load_project("examples/legacy/Huy_hieu_Saigon_0.1.2.muitheu")
    assert all(r.style==RegionStyle() and r.satin_rails is None for r in legacy.regions)
    with pytest.raises(DigitizeError):RegionStyle(underlay_spacing_mm=None).validate()
    with pytest.raises(DigitizeError):RegionStyle(row_spacing_mm=.01).validate()


def test_compensation_is_asymmetric_overlap_stays_inside_later_neighbors():
    first=Region("left","a",box(10,10,50,90),angle_deg=0,
                 style=RegionStyle(compensation_left_mm=.1,compensation_right_mm=.4))
    second=Region("right","a",box(50,10,90,90))
    source=art([first,second]);shapes,_=effective_shapes(source,options(),source.layers)
    assert shapes["left"].bounds==pytest.approx((3.9,4,20.4,36))
    first=replace(first,style=RegionStyle(overlap_mm=.3))
    source=art([first,second]);shapes,_=effective_shapes(source,options(),source.layers)
    expanded=shapes["left"];nominal=affinity.scale(first.geometry_px,.4,.4,origin=(0,0))
    neighbor=affinity.scale(second.geometry_px,.4,.4,origin=(0,0))
    assert expanded.bounds[2]==pytest.approx(20.3)
    assert expanded.difference(nominal.union(neighbor)).area<1e-8
    source.regions.reverse();reverse,_=effective_shapes(source,options(),source.layers)
    assert reverse["left"].bounds[2]==20


def test_underlay_and_anchor_connections_avoid_holes_and_stay_below_two_mm():
    shape=box(2,2,38,38).difference(box(14,14,26,26))
    paths=underlay_paths(shape,"edge_tatami",15,1.2,.25)
    assert len(paths)>2
    for path in paths:
        for a,b in zip(path,path[1:]):
            assert shape.buffer(.04).covers(LineString([a,b]))
            assert hypot(b[0]-a[0],b[1]-a[1])<=2.001
    route=safe_path(shape,(5,20),(35,20))
    assert route is not None and len(route)>3
    assert all(shape.buffer(.085).covers(LineString([a,b])) for a,b in zip(route,route[1:]))


def test_object_order_improves_estimated_connections_and_keeps_overlapping_order():
    regions=[Region("start","a",box(0,0,5,5)),Region("far","a",box(90,0,95,5)),
             Region("near","a",box(8,0,13,5)),Region("middle","a",box(40,0,45,5))]
    layers=art(regions).layers
    order=ordered_regions(regions,layers,True)
    assert [r.id for r in order]==["start","near","middle","far"]
    stacked=[Region("early","a",box(40,0,90,50)),Region("late","a",box(0,0,50,50)),Region("third","a",box(95,60,100,65))]
    ids=[r.id for r in ordered_regions(stacked,layers,True)]
    assert ids.index("early")<ids.index("late")


@pytest.mark.parametrize("engine",["native","inkstitch"])
def test_per_region_density_underlay_and_entry_exit_are_in_actual_needle_stream(engine,tmp_path):
    source=art([Region("a","a",box(5,5,45,95),angle_deg=0,
                      style=RegionStyle(row_spacing_mm=.3,underlay_mode="edge_tatami"),entry_px=(5,5),exit_px=(45,95)),
                Region("b","a",box(55,5,95,95),angle_deg=90,
                      style=RegionStyle(row_spacing_mm=.6,underlay_mode="none"))])
    plan=generate_plan(source,replace(options(),engine=engine,optimize_connections=True,trim_jumps=True))
    assert plan.engine_info["object_properties"] and plan.color_changes==0
    assert not any(a.kind==b.kind=="trim" and (a.x,a.y)==(b.x,b.y) for a,b in zip(plan.commands,plan.commands[1:]))
    needles=[c for c in plan.commands if c.region_id=="a" and c.kind=="stitch"]
    assert (needles[0].x,needles[0].y)==(-18,-18) and (needles[-1].x,needles[-1].y)==(-2,18)
    assert any(c.phase=="underlay" and c.region_id=="a" for c in needles)
    assert not any(c.phase=="underlay" and c.region_id=="b" for c in plan.commands)
    counts={key:sum(c.kind=="stitch" and c.region_id==key and c.phase in ("fill","satin") for c in plan.commands) for key in ("a","b")}
    assert counts["a"]>counts["b"]*1.3
    for c,line in segments(plan):
        region=next(r for r in source.regions if r.id==c.region_id)
        allowed=affinity.translate(affinity.scale(region.geometry_px,.4,.4,origin=(0,0)),-20,-20).buffer(.18)
        assert allowed.covers(line)
    files=export_bundle(plan,tmp_path/engine,formats=("dst","pes","exp","jef","vp3"))
    report=json.loads(next(p for p in files if p.name.endswith("_report.json")).read_text(encoding="utf-8"))
    assert len(report["readback"])==5 and all(r["coordinates_match"] for r in report["readback"].values())
    assert report["regions"][0]["style"]["row_spacing_mm"]==.3 and "preflight" in report


def test_manual_satin_rails_rungs_compensation_and_three_underlays_work_in_inkstitch():
    rails=[[(8,45),(40,40),(90,43)],[(8,57),(40,55),(90,57)]]
    region=Region("satin","a",satin_geometry(rails),stitch_type="satin",satin_rails=rails,
                  satin_rungs=[[(40,40),(40,55)]],style=RegionStyle(underlay_mode="edge_zigzag",compensation_left_mm=.1,compensation_right_mm=.2))
    plan=generate_plan(art([region]),replace(options(),engine="inkstitch"))
    assert plan.stitch_count>150
    assert {c.phase for c in plan.commands if c.kind=="stitch"}>={"satin","underlay"}
    assert plan.engine_info["region_stitch_types"]=={"satin":"satin"}
    for c,line in segments(plan):assert line.length<=7.001


def test_preflight_locates_large_missing_patch_and_blocks_unsafe_export(tmp_path):
    source=art([Region("r","a",box(5,5,95,95))])
    commands=[Command(-18,-18,"jump","a","r"),Command(18,-18,"stitch","a","r"),Command(18,18,"end","a","r")]
    plan=StitchPlan(source,options(),commands,source.layers,[])
    issues=inspect_plan(plan)
    gap=next(i for i in issues if i.code=="coverage")
    assert gap.region_id=="r" and -18<gap.x_mm<18 and -18<gap.y_mm<18
    bad=replace(plan,commands=[*commands[:1],Command(55,0,"stitch","a","r"),commands[-1]],preflight=[])
    assert any(i.code=="hoop" for i in inspect_plan(bad))
    with pytest.raises(DigitizeError,match="kiểm tra trước xuất"):export_bundle(bad,tmp_path/"unsafe")
    assert not (tmp_path/"unsafe").exists()
