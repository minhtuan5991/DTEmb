"""Editable vector geometry; the source bitmap is never painted over."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from math import ceil, hypot
from uuid import uuid4

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, split, unary_union

from .models import DigitizeError, Region


def polygons(geometry):
    if geometry.geom_type == "Polygon": yield geometry
    elif hasattr(geometry,"geoms"):
        for part in geometry.geoms: yield from polygons(part)


def require_shape(shape):
    if shape.is_empty or not shape.is_valid or shape.area<.001:
        raise DigitizeError("Đường biên bị giao nhau hoặc vùng quá nhỏ. Hoàn tác điểm vừa chỉnh.")
    if shape.geom_type not in ("Polygon","MultiPolygon"):
        raise DigitizeError("Thao tác cần tạo mảng kín có diện tích.")
    return shape


def nodes_from_geometry(shape,tolerance=.2):
    if shape.geom_type!="Polygon":
        raise DigitizeError("Chọn một mảng liền để sửa nút; cắt nhóm vùng rời trước.")
    simplified=shape.simplify(tolerance,preserve_topology=True)
    while sum(len(r.coords) for r in [simplified.exterior,*simplified.interiors])>1500:
        tolerance*=1.5;simplified=shape.simplify(tolerance,preserve_topology=True)
    return [[[float(x),float(y),float(x),float(y),float(x),float(y)] for x,y in list(ring.coords)[:-1]]
            for ring in [simplified.exterior,*simplified.interiors]]


def geometry_from_nodes(rings,tolerance=.15):
    coordinates=[];budget=0
    def flatten(a,b,c,d,out,depth=0):
        def distance(p):
            length=hypot(d[0]-a[0],d[1]-a[1])
            return hypot(p[0]-a[0],p[1]-a[1]) if length<1e-12 else abs((d[0]-a[0])*(a[1]-p[1])-(a[0]-p[0])*(d[1]-a[1]))/length
        if max(distance(b),distance(c))<=tolerance or depth>=12:
            out.append(d);return
        mid=lambda p,q:((p[0]+q[0])/2,(p[1]+q[1])/2)
        ab,bc,cd=mid(a,b),mid(b,c),mid(c,d)
        abc,bcd=mid(ab,bc),mid(bc,cd);m=mid(abc,bcd)
        flatten(a,ab,abc,m,out,depth+1);flatten(m,bcd,cd,d,out,depth+1)
    for ring in rings:
        if len(ring)<3:raise DigitizeError("Đường kín cần ít nhất ba nút.")
        points=[tuple(ring[0][:2])]
        for a,b in zip(ring,ring[1:]+ring[:1]):flatten(tuple(a[:2]),tuple(a[4:6]),tuple(b[2:4]),tuple(b[:2]),points)
        budget+=len(points)
        if budget>100000:raise DigitizeError("Đường cong quá phức tạp; giảm số nút.")
        coordinates.append(points)
    return require_shape(Polygon(coordinates[0],coordinates[1:]))


def moved_node(rings,ring,index,point,handle=None):
    data=deepcopy(rings);node=data[ring][index]
    if handle in (2,4):node[handle:handle+2]=point
    else:
        dx,dy=point[0]-node[0],point[1]-node[1]
        for k in (0,2,4):node[k]+=dx;node[k+1]+=dy
    return data


def toggle_curve(rings,ring,index):
    data=deepcopy(rings);nodes=data[ring];node=nodes[index]
    if node[2:4]!=node[:2] or node[4:6]!=node[:2]:node[2:6]=node[:2]*2
    else:
        previous,following=nodes[index-1],nodes[(index+1)%len(nodes)]
        dx,dy=(following[0]-previous[0])/6,(following[1]-previous[1])/6
        node[2:6]=[node[0]-dx,node[1]-dy,node[0]+dx,node[1]+dy]
    return data


def translate_region(region,dx,dy):
    shift=lambda p:(p[0]+dx,p[1]+dy) if p is not None else None
    curves=deepcopy(region.curves)
    if curves:
        for ring in curves:
            for node in ring:
                for k in (0,2,4):node[k]+=dx;node[k+1]+=dy
    return replace(region,geometry_px=affinity.translate(region.geometry_px,dx,dy),
                   entry_px=shift(region.entry_px),exit_px=shift(region.exit_px),curves=curves,
                   satin_rails=[[shift(p) for p in rail] for rail in region.satin_rails] if region.satin_rails else None,
                   satin_rungs=[[shift(p) for p in rung] for rung in region.satin_rungs],
                   run_paths=[[shift(p) for p in path] for path in region.run_paths] if region.run_paths else None,
                   satin_paths=[[shift(p) for p in path] for path in region.satin_paths] if region.satin_paths else None)


def split_region(region,points):
    if len(points)<2:raise DigitizeError("Vẽ đường cắt xuyên qua mảng.")
    pieces=list(polygons(split(region.geometry_px,LineString(points))))
    if len(pieces)<2:raise DigitizeError("Đường cắt chưa xuyên hết vùng. Đặt đầu và cuối ra ngoài biên.")
    result=[]
    for part in pieces:
        valid=lambda point:point if point is not None and part.buffer(.01).covers(Point(point)) else None
        result.append(replace(region,id="edit-"+uuid4().hex[:12],geometry_px=require_shape(part),curves=None,
                              satin_rails=None,satin_rungs=[],run_paths=None,
                              entry_px=valid(region.entry_px),exit_px=valid(region.exit_px)))
    return result


def merge_regions(regions):
    if len(regions)<2:raise DigitizeError("Giữ Ctrl và chọn ít nhất hai vùng để gộp.")
    if len({r.layer_id for r in regions})!=1:raise DigitizeError("Chỉ gộp các vùng cùng một lớp chỉ.")
    shape=require_shape(unary_union([r.geometry_px for r in regions]))
    if shape.geom_type!="Polygon":raise DigitizeError("Các vùng chưa chạm nhau. Di chuyển hoặc chỉnh biên trước khi gộp.")
    return replace(regions[0],geometry_px=shape,curves=None,satin_rails=None,satin_rungs=[],run_paths=None,entry_px=None,exit_px=None)


def add_hole(region,points):
    hole=require_shape(Polygon(points))
    if not region.geometry_px.contains(hole):raise DigitizeError("Lỗ phải nằm hoàn toàn bên trong mảng đã chọn.")
    return replace(region,geometry_px=require_shape(region.geometry_px.difference(hole)),curves=None,satin_rails=None,satin_rungs=[])


def fill_hole(region,point):
    shape=region.geometry_px
    if shape.geom_type!="Polygon":raise DigitizeError("Chọn một mảng liền để lấp lỗ.")
    holes=[ring for ring in shape.interiors if not Polygon(ring).covers(Point(point))]
    if len(holes)==len(shape.interiors):raise DigitizeError("Bấm vào phần rỗng cần lấp trong vùng đã chọn.")
    return replace(region,geometry_px=Polygon(shape.exterior,holes),curves=None)


def snap_to_region(region,point):
    target=nearest_points(region.geometry_px.boundary,Point(point))[0]
    return target.x,target.y


def satin_geometry(rails):
    if len(rails)!=2 or any(len(rail)<2 for rail in rails):raise DigitizeError("Vẽ đủ hai biên cột Satin.")
    closed=[LineString(rail).is_ring for rail in rails]
    if all(closed):
        a,b=map(Polygon,rails)
        if a.contains(b):return require_shape(Polygon(a.exterior,[b.exterior]))
        if b.contains(a):return require_shape(Polygon(b.exterior,[a.exterior]))
        raise DigitizeError("Hai biên Satin kín cần lồng nhau, không cắt nhau.")
    if LineString(rails[0]).intersects(LineString(rails[1])):raise DigitizeError("Hai biên Satin bị giao nhau.")
    return require_shape(Polygon([*rails[0],*reversed(rails[1])]))


def automatic_rails(shape,step=.5):
    if shape.geom_type!="Polygon" or shape.interiors:raise DigitizeError("Cột Satin cần mảng đơn không có lỗ; cắt thành các cột nhỏ trước.")
    corners=list(shape.minimum_rotated_rectangle.exterior.coords)
    a,b=max(zip(corners,corners[1:]),key=lambda pair:hypot(pair[1][0]-pair[0][0],pair[1][1]-pair[0][1]))
    length=hypot(b[0]-a[0],b[1]-a[1]);ux,uy=(b[0]-a[0])/length,(b[1]-a[1])/length
    nx,ny=-uy,ux;lo=min(x*ux+y*uy for x,y in corners);hi=max(x*ux+y*uy for x,y in corners)
    center=shape.centroid;offset=center.x*nx+center.y*ny;inset=min(.08,(hi-lo)*.02)
    rails=[[],[]];count=max(3,min(300,ceil(length/step)+1))
    for i in range(count):
        t=lo+inset+(hi-lo-2*inset)*i/(count-1);x,y=t*ux+offset*nx,t*uy+offset*ny
        cut=shape.intersection(LineString([(x-nx*2000,y-ny*2000),(x+nx*2000,y+ny*2000)]))
        if cut.geom_type!="LineString" or cut.length<.05:raise DigitizeError("Vùng có nhánh hoặc chỗ thắt; chia nhỏ cột hoặc vẽ hai biên thủ công.")
        points=sorted((cut.coords[0],cut.coords[-1]),key=lambda p:p[0]*nx+p[1]*ny)
        for rail,p in zip(rails,points):rail.append(p)
    return rails


def asymmetric_expand(shape,left,right,angle):
    if not left and not right:return shape
    rotated=affinity.rotate(shape,angle,origin=(0,0));sweeps=[affinity.translate(rotated,-left,0),affinity.translate(rotated,right,0)]
    for polygon in polygons(rotated):
        for ring in [polygon.exterior,*polygon.interiors]:
            for a,b in zip(ring.coords,list(ring.coords)[1:]):
                quad=Polygon([(a[0]-left,a[1]),(b[0]-left,b[1]),(b[0]+right,b[1]),(a[0]+right,a[1])])
                if quad.area>1e-12:sweeps.append(quad)
    return affinity.rotate(unary_union(sweeps),-angle,origin=(0,0))


def sample_path(points,max_length=2.):
    out=[tuple(points[0])]
    for a,b in zip(points,points[1:]):
        parts=max(1,ceil(hypot(b[0]-a[0],b[1]-a[1])/max_length))
        out.extend((a[0]+(b[0]-a[0])*i/parts,a[1]+(b[1]-a[1])*i/parts) for i in range(1,parts+1))
    return out
