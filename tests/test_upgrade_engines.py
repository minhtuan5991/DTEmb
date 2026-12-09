from dataclasses import replace
from math import hypot
from pathlib import Path
import subprocess
import sys
from threading import Event, Timer

import pyembroidery as emb
import pytest
from PIL import Image
from shapely.geometry import LineString, Polygon, box

from muitheu.engines import generate_plan
from muitheu.export import export_bundle
from muitheu.models import Artwork, Cancelled, DigitizeError, Layer, Region, Settings
from muitheu import inkstitch_engine as ink


def test_shared_edge_conditioning_reduces_stair_steps_without_losing_holes_or_color_coverage():
    import numpy as np
    from shapely import affinity, coverage_is_valid
    from muitheu.coverage import coverage_polygons, boundary_deviation
    y,x=np.mgrid[:120,:120]
    labels=(x>y).astype(np.int32)
    labels[(x-90)**2+(y-30)**2<7**2]=-1
    shapes,colors=coverage_polygons(labels)
    art=Artwork(None,"Biên chung",Image.new("RGBA",(120,120)),(120,120),(0,0,120,120),
                [Layer("0","#285b4b","Xanh"),Layer("1","#eb9b38","Vàng")],
                [Region(str(i),str(c),g) for i,(g,c) in enumerate(zip(shapes,colors))],routing_version=2)
    original=[affinity.scale(g,8/120,8/120,origin=(0,0)) for g in shapes]
    prepared=ink._condition_shapes(art,8)
    def vertices(g):return len(g.exterior.coords)+sum(len(r.coords) for r in g.interiors)
    assert coverage_is_valid(prepared)
    assert sum(vertices(g) for g in prepared) < sum(vertices(g) for g in original)*.5
    assert [len(g.interiors) for g in original] == [len(g.interiors) for g in prepared]
    assert all(boundary_deviation(a,b)<=ink.BOUNDARY_TOLERANCE_MM for a,b in zip(original,prepared))
    # Every shared seam is represented by one common arc, not two approximations.
    assert prepared[0].boundary.intersection(prepared[1].boundary).length > 8


def test_complex_fill_bands_share_one_grating_and_expand_only_the_whole_shape():
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from shapely import affinity,coverage_is_valid
    shape=box(0,0,40,40).difference(unary_union([Point(x,y).buffer(1.2) for x in (8,20,32) for y in (8,20,32)]))
    fragments,expanded=ink._fill_bands(shape,35,.4,.15)
    assert expanded and len(fragments)>2 and coverage_is_valid(fragments)
    assert unary_union(fragments).symmetric_difference(shape.buffer(.15)).area<1e-7
    rotated=[affinity.rotate(g,35,origin=(0,0)) for g in fragments]
    # All internal cut positions are half a row away from the global grating.
    for fragment in rotated[:-1]:
        row=(fragment.bounds[3]-.2)/.4
        assert abs(row-round(row)) < 1e-9


def test_complex_ink_fill_keeps_holes_and_covers_band_seams(tmp_path):
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from shapely import affinity
    shape=box(0,0,100,100).difference(unary_union([Point(x,y).buffer(3) for x in (20,50,80) for y in (20,50,80)]))
    art=artwork([Region("complex","a",shape,angle_deg=0)])
    plan=generate_plan(art,options("inkstitch"))
    assert plan.engine_info["fill_fragments"]>1 and plan.color_changes==0
    allowed=affinity.translate(affinity.scale(shape,.4,.4,origin=(0,0)),-20,-20)
    lines=[LineString([a,b]) for _,a,b in sewn_segments(plan)]
    assert all(line.difference(allowed.buffer(.18)).length<.01 for line in lines)
    stitched=unary_union([line.buffer(.22) for line in lines])
    assert allowed.buffer(-.25).difference(stitched).area < allowed.area*.005
    assert all(not stitched.covers(Point(x,y)) for x in (-12,0,12) for y in (-12,0,12))


def artwork(regions, layers=None):
    return Artwork(None, "Góc và độ phủ", Image.new("RGBA", (100, 100)),
                   (100, 100), (0, 0, 100, 100), layers or [Layer("a", "#eb9b38", "Vàng", angle_deg=37)],
                   regions, routing_version=2)


def options(engine="native", **kwargs):
    return Settings(engine=engine, width_mm=40, hoop_width_mm=100, hoop_height_mm=100, colors=1,
                    angle_deg=22, connector_policy="short", **kwargs)


def sewn_segments(plan):
    position = (0, 0)
    for command in plan.commands:
        point = command.x, command.y
        if command.kind == "stitch" and point != position:
            yield command, position, point
        position = point


@pytest.mark.parametrize("engine", ["native", "zigzag", "inkstitch"])
def test_actual_region_angles_override_layer_and_global_without_extra_color_changes(engine):
    art = artwork([Region("horizontal", "a", box(5, 10, 45, 90), angle_deg=0),
                   Region("vertical", "a", box(55, 10, 95, 90), angle_deg=90)])
    plan = generate_plan(art, options(engine))
    totals = {r.id: [0., 0.] for r in art.regions}
    for command, a, b in sewn_segments(plan):
        dx, dy = abs(b[0]-a[0]), abs(b[1]-a[1])
        length = hypot(dx, dy)
        if length < 1.4: continue
        totals[command.region_id][0] += length
        if (command.region_id == "horizontal" and dy <= .11) or (command.region_id == "vertical" and dx <= .11):
            totals[command.region_id][1] += length
    assert plan.color_changes == 0 and len(plan.layers) == 1
    for total, aligned in totals.values():
        assert total > 100 and aligned/total > .9


@pytest.fixture(scope="module")
def ink_satin():
    art = artwork([Region("column", "a", box(5, 42.5, 95, 57.5), stitch_type="satin")])
    return generate_plan(art, options("inkstitch", satin_max_length_mm=7))


def test_inkstitch_uses_real_satin_rails_and_source_rgb(ink_satin):
    assert ink_satin.engine_info["sha256"] == ink.EXPECTED_SHA256
    assert ink_satin.engine_info["region_stitch_types"] == {"column": "satin"}
    assert ink_satin.layers[0].color == "#eb9b38"
    lengths = [hypot(b[0]-a[0], b[1]-a[1]) for _, a, b in sewn_segments(ink_satin)]
    assert sum(length > 5.5 for length in lengths) >= 40
    assert max(lengths) <= 7.001


def test_inkstitch_batches_keep_every_region_and_only_one_end(tmp_path):
    layers=[Layer("a","#285b4b","Xanh"),Layer("b","#eb9b38","Vàng")]
    regions=[Region(f"r{y}-{x}","a" if y<2 else "b",box(3+13*x,5+22*y,12+13*x,16+22*y),angle_deg=0 if y<2 else 90)
             for y in range(4) for x in range(7)]
    art=artwork(regions,layers)
    plan=generate_plan(art,options("inkstitch",trim_jumps=True))
    assert plan.engine_info["batches"]==2
    assert plan.color_changes==1 and [l.color for l in plan.layers]==[l.color for l in layers]
    assert sum(c.kind=="end" for c in plan.commands)==1 and plan.commands[-1].kind=="end"
    assert {c.region_id for c in plan.commands if c.kind=="stitch"}=={r.id for r in regions}
    from shapely import affinity
    shapes={r.id:affinity.translate(affinity.scale(r.geometry_px,.4,.4,origin=(0,0)),-20,-20).buffer(.18) for r in regions}
    for c,a,b in sewn_segments(plan):assert shapes[c.region_id].covers(LineString([a,b]))
    files=export_bundle(plan,tmp_path,formats=("dst","pes","exp","jef","vp3"))
    expected=[(round(c.x*10),round(c.y*10)) for c in plan.commands if c.kind=="stitch"]
    for file in files:
        if file.suffix[1:] not in {"dst","pes","exp","jef","vp3"}:continue
        p=emb.read(str(file))
        assert [(round(x),round(y)) for x,y,flag in p.stitches if flag&emb.COMMAND_MASK==emb.STITCH]==expected


def test_inkstitch_actual_needles_survive_all_five_formats(tmp_path, ink_satin):
    files = export_bundle(ink_satin, tmp_path, formats=("dst", "pes", "exp", "jef", "vp3"))
    expected = [(round(c.x*10), round(c.y*10)) for c in ink_satin.commands if c.kind == "stitch"]
    for path in files:
        if path.suffix[1:] not in {"dst", "pes", "exp", "jef", "vp3"}: continue
        pattern = emb.read(str(path))
        assert [(round(x), round(y)) for x, y, flag in pattern.stitches if flag & emb.COMMAND_MASK == emb.STITCH] == expected


def test_native_explicit_tatami_and_compensation_improve_boundary_coverage():
    art = artwork([Region("box", "a", box(0, 0, 100, 100), stitch_type="tatami", angle_deg=0)])
    base = generate_plan(art, options())
    compensated = generate_plan(art, options(pull_compensation_mm=.2, underlay=True))
    assert compensated.bounds[0] < base.bounds[0] and compensated.bounds[2] > base.bounds[2]
    assert any(c.phase == "underlay" for c in compensated.commands)
    assert compensated.stitch_count > base.stitch_count
    # At the chosen virtual 0.4 mm thread width, parallel top rows cover the
    # rectangle interior; stitch count alone would not establish this.
    top = [LineString([a,b]).buffer(.205) for c,a,b in sewn_segments(compensated) if c.phase == "fill"]
    from shapely.ops import unary_union
    assert box(-19.8,-19.8,19.8,19.8).difference(unary_union(top)).area < .1
    with pytest.raises(DigitizeError, match="vượt khung"):
        generate_plan(art, replace(options(pull_compensation_mm=.5), hoop_width_mm=40, hoop_height_mm=40))


def test_short_native_connectors_trim_rejected_diagonals():
    shape = Polygon([(0,0),(100,12),(100,100),(0,100)])
    art = artwork([Region("slope", "a", shape, angle_deg=0)])
    plan = generate_plan(art, options())
    assert any(c.kind == "trim" for c in plan.commands)
    diagonals = [hypot(b[0]-a[0],b[1]-a[1]) for _,a,b in sewn_segments(plan)
                 if abs(b[1]-a[1]) > .11]
    assert max(diagonals, default=0) <= 1.3
    for i,c in enumerate(plan.commands):
        if c.kind == "trim": assert plan.commands[i+1].kind == "jump"


def test_inkstitch_cancel_terminates_the_child(tmp_path, monkeypatch):
    source = tmp_path/"regions.svg"; source.write_text("<svg/>")
    output = tmp_path/"out.json"
    real_popen = subprocess.Popen
    children = []
    def sleeper(*args, **kwargs):
        child = real_popen([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)
        children.append(child)
        return child
    monkeypatch.setattr(ink.subprocess, "Popen", sleeper)
    cancel = Event(); timer = Timer(.25, cancel.set); timer.start()
    try:
        with pytest.raises(Cancelled): ink._run(Path(sys.executable), source, output, cancel)
    finally: timer.cancel()
    assert children and children[0].poll() is not None


def test_cancelling_batched_work_terminates_all_children(tmp_path,monkeypatch):
    real_popen=subprocess.Popen;children=[]
    def sleeper(*args,**kwargs):
        child=real_popen([sys.executable,"-c","import time; time.sleep(60)"],**kwargs)
        children.append(child);return child
    monkeypatch.setattr(ink.subprocess,"Popen",sleeper)
    monkeypatch.setattr(ink,"BATCH_OBJECTS",1)
    data=b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/><path d="M0 0L1 1"/><path d="M0 0L1 1"/><path d="M0 0L1 1"/></svg>'
    cancel=Event();timer=Timer(.5,cancel.set);timer.start()
    try:
        with pytest.raises(Cancelled):ink._run_batches(Path(sys.executable),data,tmp_path,cancel)
    finally:timer.cancel()
    assert 1<=len(children)<=3 and all(child.poll() is not None for child in children)


def test_inkstitch_modified_binary_is_rejected(tmp_path, monkeypatch):
    exe = tmp_path/"runtime/bin/inkstitch.exe"; exe.parent.mkdir(parents=True)
    exe.write_bytes(b"not the verified runtime")
    (tmp_path/"ORIGIN.json").write_text('{"version":"3.3.0","binary_sha256":"altered"}')
    monkeypatch.setattr(ink,"binary_path",lambda:exe)
    with pytest.raises(DigitizeError,match="không khớp"):
        generate_plan(artwork([Region("box","a",box(0,0,100,100))]),options("inkstitch"))
