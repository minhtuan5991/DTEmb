"""Object-level planning shared by the offline engines.

The legacy path is kept untouched. This path resolves object inheritance,
lays underlay before cover stitches, preserves source IDs, and joins anchors
against actual region geometry instead of drawing hidden straight connectors.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from heapq import heappop, heappush
from math import cos,hypot,radians,sin

from shapely import affinity
from shapely.geometry import LineString,Point
from shapely.ops import unary_union

from .artwork import check_cancel
from .models import Command,DigitizeError,RegionStyle,StitchPlan
from .object_ops import automatic_rails,asymmetric_expand,polygons,sample_path,satin_geometry


def needed(artwork,settings):
    return bool(settings.seam_overlap_mm) or settings.optimize_connections or any(r.style!=RegionStyle() or r.entry_px is not None or r.exit_px is not None
        or r.satin_rails is not None or r.run_paths is not None or r.satin_paths is not None for r in artwork.regions)


def resolved(region,settings):
    return replace(settings,**region.style.overrides())


def angle_of(region,layer,settings):
    return region.angle_deg if region.angle_deg is not None else layer.angle_deg if layer.angle_deg is not None else settings.angle_deg


def mode_of(region,settings,shape):
    from .zigzag_engine import _auto_type
    mode=settings.stitch_mode if region.stitch_type=="inherit" else region.stitch_type
    return _auto_type(shape) if mode=="auto" else mode


def ordered_regions(regions,layers,optimize,cancel=None):
    """Nearest eligible object within a thread layer; overlapping order is fixed."""
    result=[];cursor=None
    for layer in layers:
        if not layer.enabled:continue
        pending=[r for r in regions if r.layer_id==layer.id]
        if not optimize or len(pending)<2:
            result.extend(pending)
            if pending:cursor=pending[-1].exit_px or tuple(pending[-1].geometry_px.centroid.coords[0])
            continue
        before={r.id:set() for r in pending}
        for i,a in enumerate(pending):
            check_cancel(cancel)
            for b in pending[i+1:]:
                if a.geometry_px.intersects(b.geometry_px) and a.geometry_px.intersection(b.geometry_px).area>1e-8:
                    before[b.id].add(a.id)
        remaining={r.id:r for r in pending};centers={r.id:tuple(r.geometry_px.centroid.coords[0]) for r in pending}
        cursor=cursor or (pending[0].geometry_px.bounds[0],pending[0].geometry_px.bounds[1])
        while remaining:
            check_cancel(cancel)
            candidates=[r for r in remaining.values() if not before[r.id].intersection(remaining)]
            def distance(r):
                p=r.entry_px or centers[r.id]
                return (hypot(p[0]-cursor[0],p[1]-cursor[1]),pending.index(r))
            chosen=min(candidates,key=distance);result.append(chosen);remaining.pop(chosen.id)
            cursor=chosen.exit_px or centers[chosen.id]
    return result


def _offset_rails(rails,left,right):
    a,b=map(LineString,rails)
    if Point(a.coords[0]).distance(Point(b.coords[0]))>Point(a.coords[0]).distance(Point(b.coords[-1])):
        b=LineString(list(b.coords)[::-1])
    count=max(3,min(300,max(len(a.coords),len(b.coords))))
    result=[[],[]]
    for i in range(count):
        aa,bb=a.interpolate(i/(count-1),normalized=True),b.interpolate(i/(count-1),normalized=True)
        length=aa.distance(bb)
        if length<.02:raise DigitizeError("Hai biên Satin chạm hoặc thắt quá nhỏ.")
        ux,uy=(bb.x-aa.x)/length,(bb.y-aa.y)/length
        result[0].append((aa.x-ux*left,aa.y-uy*left));result[1].append((bb.x+ux*right,bb.y+uy*right))
    satin_geometry(result)
    return result


def effective_shapes(artwork,settings,layers,regions=None,cancel=None):
    scale=settings.width_mm/artwork.image.width
    if settings.engine=="inkstitch":
        from .inkstitch_engine import _condition_shapes
        source=dict(zip((r.id for r in artwork.regions),_condition_shapes(artwork,settings.width_mm,cancel)))
    else:source={r.id:affinity.scale(r.geometry_px,scale,scale,origin=(0,0)) for r in artwork.regions}
    active={l.id:l for l in layers if l.enabled};result={};rails={}
    order=[r for r in (regions if regions is not None else ordered_regions(artwork.regions,layers,settings.optimize_connections,cancel)) if r.layer_id in active]
    overlap_tree=None
    if settings.seam_overlap_mm or any(r.style.overlap_mm for r in order):
        from shapely import STRtree
        overlap_tree=STRtree([source[r.id] for r in order])
    for i,r in enumerate(order):
        check_cancel(cancel)
        cfg=resolved(r,settings);shape=source[r.id];style=r.style;angle=angle_of(r,active[r.layer_id],cfg)
        mode=mode_of(r,cfg,shape)
        left=style.compensation_left_mm;right=style.compensation_right_mm
        if mode=='satin' and r.satin_paths:
            if left is not None or right is not None:raise DigitizeError('Cột font gốc dùng bù đều. Để bù riêng hai bên, dựng lại hai biên cột.')
            if cfg.pull_compensation_mm:shape=shape.buffer(cfg.pull_compensation_mm)
        elif mode=="satin":
            current=([[ (x*scale,y*scale) for x,y in rail] for rail in r.satin_rails]
                     if r.satin_rails else automatic_rails(shape))
            left=cfg.pull_compensation_mm if left is None else left
            right=cfg.pull_compensation_mm if right is None else right
            current=_offset_rails(current,left,right) if left or right else current
            rails[r.id]=current
            shape=satin_geometry(current)
        elif mode!="run":
            if left is not None or right is not None:
                shape=asymmetric_expand(shape,cfg.pull_compensation_mm if left is None else left,
                                        cfg.pull_compensation_mm if right is None else right,angle)
            elif cfg.pull_compensation_mm:shape=shape.buffer(cfg.pull_compensation_mm,join_style=2)
        overlap=max(settings.seam_overlap_mm,style.overlap_mm)
        if overlap and mode=="tatami":
            # Only a later, enabled touching region can cover this extra strip.
            # Never bridge a deliberate gap or enlarge the exterior silhouette.
            neighbors=[];base=source[r.id]
            for j in overlap_tree.query(base):
                if int(j)<=i:continue
                neighbor=source[order[int(j)].id]
                if neighbor.area+1e-10<resolved(order[int(j)],settings).min_area_mm2:continue
                contact=base.intersection(neighbor)
                if contact.area>1e-10 or contact.length>1e-5:neighbors.append(neighbor)
            if neighbors:shape=shape.union(base.buffer(overlap).intersection(unary_union(neighbors)))
        elif style.overlap_mm:
            raise DigitizeError("Chồng mép riêng áp dụng cho Tatami. Với Satin, chỉnh hai biên hoặc bù hai bên.")
        result[r.id]=shape
    return result,rails


def _join_paths(paths,shape):
    result=[];inside=shape.buffer(.04)
    for path in paths:
        if len(path)<2:continue
        if result and hypot(path[0][0]-result[-1][-1][0],path[0][1]-result[-1][-1][1])<=2 and inside.covers(LineString([result[-1][-1],path[0]])):
            result[-1].extend(sample_path([result[-1][-1],path[0]])[1:]);result[-1].extend(path[1:])
        else:result.append(path)
    return result


def underlay_paths(shape,mode,angle,spacing,inset,rails=None,cancel=None):
    if mode=="none":return []
    inner=shape.buffer(-inset)
    if inner.is_empty:return []
    paths=[]
    edge=mode in ("edge","edge_tatami","edge_zigzag")
    if edge:
        for part in polygons(inner):
            for ring in [part.exterior,*part.interiors]:paths.append(sample_path(list(ring.coords)))
    if mode in ("center","zigzag","edge_zigzag"):
        values=rails or automatic_rails(inner)
        a,b=map(LineString,values);steps=max(3,min(5000,int(max(a.length,b.length)/spacing)+1));current=[]
        for i in range(steps):
            check_cancel(cancel);p,q=a.interpolate(i/(steps-1),normalized=True),b.interpolate(i/(steps-1),normalized=True)
            if mode=="center":point=((p.x+q.x)/2,(p.y+q.y)/2)
            else:
                fraction=.15 if i%2==0 else .85;point=(p.x+(q.x-p.x)*fraction,p.y+(q.y-p.y)*fraction)
            if current and not shape.buffer(.04).covers(LineString([current[-1],point])):
                if len(current)>1:paths.append(sample_path(current))
                current=[]
            current.append(point)
        if len(current)>1:paths.append(sample_path(current))
    if mode in ("tatami","edge_tatami","double_tatami"):
        from .stitches import _row_tracks
        for direction in ([angle+45,angle-45] if mode=="double_tatami" else [angle]):
            rotated=affinity.rotate(inner,direction,origin=(0,0));theta=radians(-direction)
            convert=lambda x,y:(x*cos(theta)-y*sin(theta),x*sin(theta)+y*cos(theta))
            for track in _row_tracks(rotated,spacing,cancel):
                for j,(left,right,y) in enumerate(track):
                    ends=[convert(left,y),convert(right,y)]
                    if j%2:ends.reverse()
                    paths.append(sample_path(ends))
    return _join_paths(paths,shape)


def safe_path(shape,start,end,cancel=None):
    inside=shape.buffer(.085)
    if inside.covers(LineString([start,end])):return sample_path([start,end])
    simplified=shape.simplify(.035,preserve_topology=True)
    vertices=[p for polygon in polygons(simplified) for ring in [polygon.exterior,*polygon.interiors] for p in list(ring.coords)[:-1]]
    if len(vertices)>280:return None
    nodes=[start,end,*vertices];distance={0:0};parents={};queue=[(0,0)];visited=set()
    while queue:
        cost,i=heappop(queue)
        if i in visited:continue
        visited.add(i);check_cancel(cancel)
        if i==1:
            route=[end]
            while i!=0:i=parents[i];route.append(nodes[i])
            return sample_path(route[::-1])
        for j,point in enumerate(nodes):
            if j in visited:continue
            candidate=cost+hypot(point[0]-nodes[i][0],point[1]-nodes[i][1])
            if candidate<distance.get(j,float("inf")) and inside.covers(LineString([nodes[i],point])):
                distance[j]=candidate;parents[j]=i;heappush(queue,(candidate,j))
    return None


def _anchor_commands(commands,region,shape,scale,width,height,cancel):
    if region.entry_px is None and region.exit_px is None:return commands
    convert=lambda p:(round(p[0]*scale-width/2,1),round(p[1]*scale-height/2,1))
    mask=affinity.translate(shape,-width/2,-height/2)
    def connector(start,end):
        route=safe_path(mask,start,end,cancel)
        if route is None:
            return [Command(*start,"trim",region.layer_id,region.id,"travel"),Command(*end,"jump",region.layer_id,region.id,"travel")]
        return [Command(round(x,1),round(y,1),"stitch",region.layer_id,region.id,"travel") for x,y in route[1:]]
    result=list(commands)
    if region.entry_px is not None:
        first=next((c for c in result if c.kind=="stitch"),None)
        if first:
            point=convert(region.entry_px)
            if not mask.buffer(.15).covers(Point(point)):raise DigitizeError("Điểm vào nằm ngoài vùng; đặt lại trên biên.")
            index=result.index(first);result=result[index:]
            result=[Command(*point,"jump",region.layer_id,region.id,"travel"),Command(*point,"stitch",region.layer_id,region.id,"travel"),
                    *connector(point,(first.x,first.y)),*result]
    if region.exit_px is not None:
        last=next((c for c in reversed(result) if c.kind=="stitch"),None)
        if last:
            point=convert(region.exit_px)
            if not mask.buffer(.15).covers(Point(point)):raise DigitizeError("Điểm ra nằm ngoài vùng; đặt lại trên biên.")
            result=result[:len(result)-next(i for i,c in enumerate(reversed(result)) if c.kind=="stitch")]
            result.extend(connector((last.x,last.y),point))
            if not result or result[-1].kind!="stitch":result.append(Command(*point,"stitch",region.layer_id,region.id,"travel"))
    return result


def generate_plan(artwork,settings,*,layers=None,cancel=None,progress=None):
    selected=deepcopy(artwork.layers if layers is None else layers)
    if settings.engine=="zigzag":
        raise DigitizeError("Thuộc tính đối tượng, cột Satin và điểm vào/ra mới cần Ink/Stitch hoặc Tatami gốc. Hãy chọn Ink/Stitch.")
    scale=settings.width_mm/artwork.image.width;height=artwork.height_mm(settings.width_mm)
    if settings.width_mm>settings.hoop_width_mm+1e-6 or height>settings.hoop_height_mm+1e-6:
        raise DigitizeError("Mẫu vượt khung thêu. Chọn khung lớn hơn hoặc giảm kích thước.")
    eligible=[r for r in artwork.regions if r.geometry_px.area*scale*scale>=resolved(r,settings).min_area_mm2]
    filtered=len(artwork.regions)-len(eligible)
    order=ordered_regions(eligible,selected,settings.optimize_connections,cancel)
    if not order:raise DigitizeError("Không còn vùng có thể thêu. Bật một lớp chỉ hoặc giảm ngưỡng bỏ vùng nhỏ.")
    shapes,rails=effective_shapes(artwork,settings,selected,order,cancel)
    owners={};jobs=[];configs={};modes={};underlays={};layer_map={l.id:l for l in selected}
    effect_underlays={g['underlay_id']:g['region_ids'][0] for g in artwork.design_info.get('blend_groups',[])}
    for r in order:
        check_cancel(cancel);cfg=resolved(r,settings);shape=shapes[r.id]
        mode=mode_of(r,cfg,shape);modes[r.id]=mode;configs[r.id]=cfg
        if settings.engine=="native" and mode!="tatami":raise DigitizeError("Tatami gốc chỉ nhận Tatami; chọn Ink/Stitch cho Satin hoặc Run.")
        underlay=r.style.underlay_mode
        if underlay=='font' and not r.satin_paths:raise DigitizeError('Kiểu lót theo font chỉ dùng cho cột chữ gốc.')
        if underlay=="inherit":underlay=("edge_zigzag" if mode=="satin" else "tatami") if cfg.underlay and mode!="run" else "none"
        angle=angle_of(r,layer_map[r.layer_id],cfg)
        paths=underlay_paths(shape,'none' if underlay=='font' else underlay,r.style.underlay_angle_deg if r.style.underlay_angle_deg is not None else angle+90,
                             r.style.underlay_spacing_mm,r.style.underlay_inset_mm,rails.get(r.id),cancel)
        underlays[r.id]=paths
        style=replace(r.style,pull_compensation_mm=0,compensation_left_mm=None,compensation_right_mm=None,overlap_mm=0,underlay_mode="none")
        if r.satin_paths:style=replace(style,pull_compensation_mm=cfg.pull_compensation_mm,underlay_mode=r.style.underlay_mode)
        if paths and settings.engine=="inkstitch":
            key=r.id+"--underlay";owners[key]=(r.id,"underlay")
            jobs.append(replace(r,id=key,geometry_px=affinity.scale(shape,1/scale,1/scale,origin=(0,0)),
                                stitch_type="run",satin_rails=None,satin_rungs=[],entry_px=None,exit_px=None,
                                style=replace(style,stitch_length_mm=2,lock_stitches=False),
                                run_paths=[[(x/scale,y/scale) for x,y in path] for path in paths]))
        top=replace(r,geometry_px=affinity.scale(shape,1/scale,1/scale,origin=(0,0)),stitch_type=mode,style=style,
                    entry_px=None,exit_px=None,satin_rails=[[(x/scale,y/scale) for x,y in rail] for rail in rails[r.id]] if r.id in rails else None)
        if r.satin_rungs and r.id in rails:
            from shapely.ops import nearest_points
            top.satin_rungs=[[tuple(nearest_points(LineString(rail),Point(x*scale,y*scale))[0].coords[0][k]/scale for k in (0,1))
                              for rail,(x,y) in zip(rails[r.id],rung)] for rung in r.satin_rungs]
        jobs.append(top);owners[r.id]=(effect_underlays[r.id],'underlay') if r.id in effect_underlays else (r.id,"satin" if mode=="satin" else "fill")
    prepared=replace(artwork,regions=jobs,layers=selected,geometry_edited=True)
    base=replace(settings,underlay=False,pull_compensation_mm=0,optimize_connections=False)
    if settings.engine=="inkstitch":
        from .inkstitch_engine import generate_plan as ink
        plan=ink(prepared,base,layers=selected,cancel=cancel,progress=progress)
        moves=[replace(c,region_id=owners[c.region_id][0],phase=owners[c.region_id][1]) for c in plan.commands if c.kind not in ("color","end")]
        info=plan.engine_info;warnings=plan.warnings;skipped=plan.skipped_regions
    else:
        from .stitches import generate_plan as native
        moves=[];warnings=list(artwork.warnings);skipped=0
        for i,r in enumerate(order):
            check_cancel(cancel);top=next(j for j in jobs if j.id==r.id)
            if top.geometry_px.area*scale*scale<configs[r.id].min_area_mm2:skipped+=1;continue
            cfg=replace(configs[r.id],underlay=False,pull_compensation_mm=0,optimize_connections=False)
            layer=layer_map[r.layer_id]
            for path in underlays[r.id]:
                for j,(x,y) in enumerate(path):
                    point=round(x-settings.width_mm/2,1),round(y-height/2,1)
                    if j==0:moves.append(Command(*point,"jump",r.layer_id,r.id,"underlay"))
                    moves.append(Command(*point,"stitch",r.layer_id,r.id,"underlay"))
            part=native(replace(artwork,regions=[top],layers=[layer]),cfg,layers=[layer],cancel=cancel)
            moves.extend(c for c in part.commands if c.kind not in ("end","color"))
            if progress:progress(30+int((i+1)/len(order)*50),f"Đang tạo mũi đối tượng {i+1}/{len(order)}…")
        from . import __version__
        info={"id":"native","name":"Tatami cơ bản","version":__version__}
    joined=[]
    for r in order:
        block=[c for c in moves if c.region_id==r.id]
        joined.extend(_anchor_commands(block,r,shapes[r.id],scale,settings.width_mm,height,cancel))
    if not joined:raise DigitizeError("Không còn mũi để thêu; giảm ngưỡng lọc vùng.")
    last=joined[-1];joined.append(Command(last.x,last.y,"end",last.layer_id,last.region_id))
    from .zigzag_engine import _normalize
    commands,used,splits=_normalize(joined,settings,selected,modes,cancel,region_settings=configs)
    # The upstream plan and the final cross-object pass can both request a
    # cut before the same jump. Emit one physical trim, preserving all needles.
    compact=[]
    for command in commands:
        if (command.kind=="trim" and compact and compact[-1].kind=="trim"
                and (command.x,command.y)==(compact[-1].x,compact[-1].y)):continue
        compact.append(command)
    commands=compact
    if any(c.kind=="stitch" and (abs(c.x)>settings.hoop_width_mm/2+.1 or abs(c.y)>settings.hoop_height_mm/2+.1) for c in commands):
        raise DigitizeError("Vùng sau bù co/chồng mép vượt khung; chọn khung lớn hơn hoặc giảm bù.")
    unknown=[r.id for r in order if r.satin_paths and r.style.underlay_mode=='font' and any(r.font_underlay.values())]
    info=dict(info,object_properties=True,underlay_separated=not unknown,unknown_underlay_regions=unknown,optimized_connections=settings.optimize_connections,
              seam_overlap_mm=settings.seam_overlap_mm,
              region_order=[r.id for r in order],region_stitch_types=modes,
              region_angles={r.id:angle_of(r,layer_map[r.layer_id],configs[r.id]) for r in order})
    if splits:warnings.append(f"Đã chia {splits} mũi theo giới hạn riêng của vùng.")
    if filtered:warnings.append(f"Đã bỏ {filtered} vùng nhỏ hơn {settings.min_area_mm2:g} mm² trước khi tạo lót và lớp phủ.")
    return StitchPlan(artwork,deepcopy(settings),commands,used,list(dict.fromkeys(warnings)),skipped+filtered,info)
