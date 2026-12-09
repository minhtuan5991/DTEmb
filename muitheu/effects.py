"""Experimental two-thread row diffusion with constant combined row spacing."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict,dataclass,replace
from math import ceil,cos,sin,radians,hypot,isfinite
import re
from uuid import uuid4

from shapely import affinity,from_wkb
from shapely.geometry import LineString

from .artwork import check_cancel
from .models import DigitizeError,Layer,Region,RegionStyle
from .object_ops import sample_path


@dataclass(frozen=True)
class BlendSpec:
    spacing_mm:float|None=None
    length_mm:float|None=None
    angle_deg:float|None=None
    smooth:bool=True
    underlay:bool=False

    def validate(self):
        for key,lo,hi in (('spacing_mm',.2,2),('length_mm',.5,8),('angle_deg',-180,180)):
            value=getattr(self,key)
            if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not isfinite(value) or not lo<=value<=hi):raise DigitizeError('Thông số phối màu không hợp lệ: '+key)
        if type(self.smooth) is not bool or type(self.underlay) is not bool:raise DigitizeError('Tùy chọn phối màu không hợp lệ.')


def blend_rows(shape,angle,spacing,length,*,smooth=True,cancel=None):
    """Assign each physical fill row to exactly one color; never double fill."""
    from .stitches import _row_tracks
    rotated=affinity.rotate(shape,angle,origin=(0,0));tracks=_row_tracks(rotated,spacing,cancel)
    rows=sorted({round(y,8) for track in tracks for _,_,y in track})
    if not rows:raise DigitizeError('Mảng quá nhỏ so với khoảng hàng đã chọn.')
    lo,hi=rows[0],rows[-1];assignment={};error=.5
    for y in rows:
        t=(y-lo)/max(spacing,hi-lo)
        if smooth:t=t*t*(3-2*t)
        error+=1-t
        which=0 if error>=1 else 1
        if which==0:error-=1
        assignment[y]=which
    paths=[[],[]];counts=[0,0];theta=radians(-angle);co,si=cos(theta),sin(theta);budget=0
    convert=lambda x,y:(x*co-y*si,x*si+y*co)
    step=max(.25,length-.15)
    for track in tracks:
        for left,right,y in track:
            check_cancel(cancel);which=assignment[round(y,8)];phase=(counts[which]%4)*.25
            points=[left];x=(ceil(left/step-phase)+phase)*step
            while x<right-.08:
                if x-left>=.18:points.append(x)
                x+=step
            points.append(right)
            path=[convert(x,y) for x in points]
            if counts[which]%2:path.reverse()
            paths[which].append(path);counts[which]+=1;budget+=len(path)
            if budget>160000:raise DigitizeError('Hiệu ứng quá nhiều mũi; tăng khoảng hàng/chiều dài hoặc giảm size.')
    inside=shape.buffer(.04)
    for which in (0,1):
        joined=[]
        for path in paths[which]:
            if joined and hypot(path[0][0]-joined[-1][-1][0],path[0][1]-joined[-1][-1][1])<=max(2,spacing*3) and inside.covers(LineString([joined[-1][-1],path[0]])):
                joined[-1].extend(sample_path([joined[-1][-1],path[0]])[1:]);joined[-1].extend(path[1:])
            else:joined.append(path)
        paths[which]=joined
    return paths,counts


def create_blend(artwork,settings,region_id,color_b,spec=BlendSpec(),*,group_id=None):
    spec.validate()
    if not re.fullmatch(r'#[0-9a-fA-F]{6}',color_b):raise DigitizeError('Màu thứ hai không hợp lệ.')
    info=deepcopy(artwork.design_info);groups=info.get('blend_groups',[])
    old=next((g for g in groups if g.get('id')==group_id),None)
    layers=[replace(l) for l in artwork.layers]
    if old:
        o=old['original'];source=Region(o['id'],o['layer_id'],from_wkb(old['original_wkb']),o['stitch_type'],o['angle_deg'],RegionStyle(**o['style']),entry_px=o.get('entry_px'),exit_px=o.get('exit_px'),curves=o.get('curves'))
        a_id,b_id=old['region_ids'];b_layer=next((l for l in layers if l.id==old['second_layer_id']),None)
        if b_layer is None:raise DigitizeError('Lớp chỉ thứ hai đã bị xóa. Khôi phục vùng gốc trước.')
        b_layer.color=color_b
    else:
        if len(groups)>=40:raise DigitizeError('Mẫu hỗ trợ tối đa 40 vùng phối hai màu.')
        source=next((r for r in artwork.regions if r.id==region_id),None)
        if source is None:raise DigitizeError('Chọn một mảng kín để phối màu.')
        if source.satin_paths or source.satin_rails or source.run_paths or source.stitch_type in ('satin','run'):
            raise DigitizeError('Hiệu ứng dùng mảng Tatami; chọn mảng khác hoặc đổi loại mũi trước.')
        if len(layers)>=16:raise DigitizeError('Cần một lớp chỉ trống để thêm màu thứ hai.')
        group_id='blend-'+uuid4().hex[:12];a_id=group_id+'-a';b_id=group_id+'-b'
        original_layer=next(l for l in layers if l.id==source.layer_id)
        b_layer=Layer(group_id+'-thread',color_b,original_layer.name+' · phối',enabled=original_layer.enabled)
        layers.insert(layers.index(original_layer)+1,b_layer)
    source_layer=next(l for l in layers if l.id==source.layer_id)
    if source_layer.color.lower()==color_b.lower():raise DigitizeError('Chọn hai màu chỉ khác nhau.')
    original={'id':source.id,'layer_id':source.layer_id,'stitch_type':source.stitch_type,'angle_deg':source.angle_deg,'style':asdict(source.style),'entry_px':source.entry_px,'exit_px':source.exit_px,'curves':deepcopy(source.curves)}
    group={'id':group_id,'algorithm':'row-diffusion-v1','region_ids':[a_id,b_id],'underlay_id':group_id+'-underlay',
           'second_layer_id':b_layer.id,'original':original,'original_wkb':source.geometry_px.wkb_hex,'spec':asdict(spec)}
    style=RegionStyle(min_area_mm2=.005,pull_compensation_mm=0,underlay_mode='none')
    a=Region(a_id,source.layer_id,source.geometry_px,'run',source.angle_deg,style,run_paths=[[(0,0),(1,0)]])
    b=replace(a,id=b_id,layer_id=b_layer.id)
    removed=set(old['region_ids']+[old['underlay_id']]) if old else {source.id}
    regions=[];inserted=False
    for r in artwork.regions:
        if r.id in removed:
            if not inserted:regions.extend([a,b]);inserted=True
        else:regions.append(r)
    if not inserted:regions.extend([a,b])
    info['blend_groups']=[group if g.get('id')==group_id else g for g in groups] if old else [*groups,group]
    warning='Phối hai màu theo hàng đang ở mức thử nghiệm; kiểm tra số nhảy/cắt, độ phủ và thêu thử trên vải.'
    result=replace(artwork,layers=layers,regions=regions,design_info=info,geometry_edited=True,warnings=list(dict.fromkeys([*artwork.warnings,warning])))
    cfg=replace(settings,engine='inkstitch',colors=len(layers))
    prepared=prepare_effects(result,cfg)
    virtual={g['underlay_id'] for g in info['blend_groups']}
    return replace(prepared,regions=[r for r in prepared.regions if r.id not in virtual]),cfg,group_id


def remove_blend(artwork,settings,group_id):
    info=deepcopy(artwork.design_info);group=next((g for g in info.get('blend_groups',[]) if g.get('id')==group_id),None)
    if group is None:raise DigitizeError('Không tìm thấy hiệu ứng phối màu.')
    original=group['original'];r=Region(original['id'],original['layer_id'],from_wkb(group['original_wkb']),original['stitch_type'],original['angle_deg'],RegionStyle(**original['style']),entry_px=original.get('entry_px'),exit_px=original.get('exit_px'),curves=original.get('curves'))
    ids=set(group['region_ids']+[group['underlay_id']]);regions=[item for item in artwork.regions if item.id not in ids]+[r]
    layers=[replace(l) for l in artwork.layers if l.id!=group['second_layer_id'] or any(item.layer_id==l.id for item in regions)]
    info['blend_groups']=[g for g in info['blend_groups'] if g.get('id')!=group_id]
    warnings=list(artwork.warnings)
    if not info['blend_groups']:warnings=[w for w in warnings if not w.startswith('Phối hai màu theo hàng đang ở mức thử nghiệm;')]
    return replace(artwork,regions=regions,layers=layers,design_info=info,warnings=warnings),replace(settings,colors=len(layers))


def prepare_effects(artwork,settings,cancel=None):
    groups=artwork.design_info.get('blend_groups',[])
    if not groups:return artwork
    if not isinstance(groups,list) or len(groups)>40:raise DigitizeError('Danh sách hiệu ứng không hợp lệ.')
    from .object_engine import underlay_paths
    regions=list(artwork.regions);scale=settings.width_mm/artwork.image.width
    layer_map={l.id:l for l in artwork.layers}
    for group in groups:
        check_cancel(cancel)
        try:spec=BlendSpec(**group['spec']);spec.validate();ids=group['region_ids'];a=next(r for r in regions if r.id==ids[0]);b=next(r for r in regions if r.id==ids[1])
        except (KeyError,TypeError,StopIteration) as exc:raise DigitizeError('Vùng hiệu ứng đã thiếu dữ liệu. Hoàn tác hoặc dùng Khôi phục vùng gốc trong công cụ phối màu.') from exc
        if not a.geometry_px.equals(b.geometry_px):raise DigitizeError('Hai mảng hiệu ứng đã có biên khác nhau; khôi phục vùng gốc trước khi chỉnh lại.')
        layer=layer_map[a.layer_id];angle=spec.angle_deg if spec.angle_deg is not None else a.angle_deg if a.angle_deg is not None else layer.angle_deg if layer.angle_deg is not None else settings.angle_deg
        spacing=spec.spacing_mm or settings.row_spacing_mm;length=spec.length_mm or settings.stitch_length_mm
        shape=affinity.scale(a.geometry_px,scale,scale,origin=(0,0))
        paths,_=blend_rows(shape,angle,spacing,length,smooth=spec.smooth,cancel=cancel)
        converts=lambda values:[[(x/scale,y/scale) for x,y in path] for path in values]
        if not all(paths):raise DigitizeError('Mảng cần thêm hàng để phối đủ hai màu; giảm khoảng hàng hoặc tăng size.')
        mapping={a.id:replace(a,run_paths=converts(paths[0])),b.id:replace(b,run_paths=converts(paths[1]))}
        regions=[mapping.get(r.id,r) for r in regions if r.id!=group['underlay_id']]
        if spec.underlay:
            paths=underlay_paths(shape,'tatami',angle+90,max(1.2,spacing*3),.25,cancel=cancel)
            if paths:
                u=replace(a,id=group['underlay_id'],run_paths=converts(paths))
                index=next(i for i,r in enumerate(regions) if r.id==a.id);regions.insert(index,u)
    return replace(artwork,regions=regions)
