"""Geometry and needle-stream diagnostics, not a prediction of sewn fabric."""
from __future__ import annotations

from collections import Counter,defaultdict
from dataclasses import asdict,dataclass
from math import floor,hypot,isfinite

import cv2
import numpy as np
from PIL import Image,ImageDraw
from shapely import affinity

from .artwork import check_cancel
from .object_ops import polygons


@dataclass(frozen=True)
class Issue:
    severity: str
    code: str
    title: str
    region_id: str = ""
    x_mm: float = 0
    y_mm: float = 0
    detail: str = ""


def inspect_plan(plan,*,cancel=None,coverage=True):
    key=(id(plan.commands),tuple(plan.settings.to_dict().items()),id(plan.artwork.regions),coverage)
    if getattr(plan,"_preflight_key",None)==key:return plan.preflight
    issues=[];segments=defaultdict(list);points=defaultdict(list);short=defaultdict(list)
    width=plan.settings.width_mm;height=plan.artwork.height_mm(width);scale=width/plan.artwork.image.width
    by_id={r.id:r for r in plan.artwork.regions};previous=(0.,0.);bounds_bad=set();long_jumps={}
    noted_fonts=set()
    for group in plan.artwork.design_info.get('lettering',[]):
        try:
            from .lettering import metadata
            spec=group['spec'];data=metadata(spec['font_id']);actual=spec['size_mm']*width/group['reference_width_mm']
            low,high=data['size']*data.get('min_scale',1),data['size']*data.get('max_scale',1)
            region_id=next((key for key in group['region_ids'] if key in by_id),'')
            location=by_id[region_id].geometry_px.representative_point() if region_id else None
            x=location.x*scale-width/2 if location is not None else 0
            y=location.y*scale-height/2 if location is not None else 0
            if spec['font_id']=='glacial_tiny' and spec['font_id'] not in noted_fonts:
                noted_fonts.add(spec['font_id'])
                issues.append(Issue('notice','font-thread','Font Tiny dùng chỉ 60 wt và kim 8/60',region_id,x,y,detail='Dữ liệu font yêu cầu chỉ mảnh 60 wt và kim 8/60. Mô phỏng sợi của app minh họa 40 wt; cần thêu thử bằng đúng chỉ/kim.'))
            if actual<low-1e-6 or actual>high+1e-6:
                issues.append(Issue('warning','font-size','Cỡ chữ ngoài khuyến nghị của font',region_id,x,y,detail=f"{data['name']}: cỡ hiện tại {actual:.1f} mm, khuyến nghị {low:g}–{high:g} mm. Kiểm tra kim/chỉ và thêu thử sau đổi size."))
        except (KeyError,TypeError,ValueError,ZeroDivisionError):
            issues.append(Issue('notice','font-data','Nhóm chữ thiếu thông tin font để kiểm tra cỡ',detail='Hình học đã lưu vẫn dùng để xuất; mở Chữ thêu để kiểm tra lại nhóm.'))
    for i,c in enumerate(plan.commands):
        if i%1000==0:check_cancel(cancel)
        point=c.x,c.y
        if not all(isfinite(v) for v in point):
            issues.append(Issue("error","coordinate","Tọa độ mũi không hợp lệ",c.region_id));break
        if c.kind=="stitch":
            if (abs(c.x)>plan.settings.hoop_width_mm/2+.1 or abs(c.y)>plan.settings.hoop_height_mm/2+.1) and c.region_id not in bounds_bad:
                issues.append(Issue("error","hoop","Mũi vượt khung máy",c.region_id,c.x,c.y,"Giảm kích thước/bù co hoặc chọn khung lớn hơn."));bounds_bad.add(c.region_id)
            distance=hypot(c.x-previous[0],c.y-previous[1]);points[c.region_id].append(point)
            if .001<distance<.15:short[c.region_id].append(point)
            if distance and c.phase!="underlay":segments[c.region_id].append((previous,point))
        elif c.kind=="jump":
            distance=hypot(c.x-previous[0],c.y-previous[1])
            if distance>=15 and distance>long_jumps.get(c.region_id,(0,None))[0]:long_jumps[c.region_id]=(distance,point)
        previous=point
    for key_region,values in points.items():
        check_cancel(cancel)
        region=by_id.get(key_region)
        if not region:continue
        # First/last stitches may be ties. Short stitches are reported, never
        # deleted here; filtering them blindly can erase knots or small text.
        guarded=set(values[:5]+values[-5:]);tiny=[p for p in short[key_region] if p not in guarded]
        if len(tiny)>=5:
            p=tiny[0];issues.append(Issue("warning","short","Nhiều mũi ngắn dưới 0,15 mm",key_region,*p,
                                       f"{len(tiny)} mũi cần xem lại; có thể thuộc góc nhỏ hoặc khóa chỉ. Không tự xóa."))
        cells=Counter((floor(x/.25),floor(y/.25)) for x,y in values)
        cell,count=max(cells.items(),key=lambda pair:pair[1])
        if count>=16:issues.append(Issue("warning","dense","Điểm đâm kim tập trung",key_region,(cell[0]+.5)*.25,(cell[1]+.5)*.25,
                                       f"Có {count} lần đâm trong ô 0,25 × 0,25 mm. Kiểm tra khóa chỉ, góc cột và lớp chồng."))
    for region_id,(length,p) in long_jumps.items():
        issues.append(Issue("notice","jump","Đường nhảy dài",region_id,*p,f"Dài {length:.1f} mm. Kiểm tra điểm vào/ra và lệnh cắt của máy."))
    if coverage:
        ppm=min(12,1100/max(width,height));size=(max(1,round(width*ppm)+1),max(1,round(height*ppm)+1))
        coverage_lines=dict(segments);coverage_modes={};coverage_spacings={}
        for group in plan.artwork.design_info.get('blend_groups',[]):
            ids=group.get('region_ids',[])
            active={l.id for l in plan.layers}
            if len(ids)==2 and ids[0] in by_id and ids[1] in by_id and any(by_id[key].layer_id in active for key in ids):
                coverage_lines[ids[0]]=segments[ids[0]]+segments[ids[1]];coverage_modes[ids[0]]='tatami'
                coverage_spacings[ids[0]]=group.get('spec',{}).get('spacing_mm') or plan.settings.row_spacing_mm
        for region_id,lines in coverage_lines.items():
            check_cancel(cancel);r=by_id.get(region_id)
            if r is None:continue
            mode=coverage_modes.get(region_id,plan.engine_info.get("region_stitch_types",{}).get(region_id,r.stitch_type if r.stitch_type!="inherit" else plan.settings.stitch_mode))
            if mode=="run":continue
            spacing=coverage_spacings.get(region_id,r.style.row_spacing_mm or plan.settings.row_spacing_mm)
            if spacing>.65:continue # intentionally open stitching
            shape=affinity.scale(r.geometry_px,scale,scale,origin=(0,0)).buffer(-.2)
            if shape.is_empty or shape.area<.5:continue
            expected=Image.new("L",size);draw=ImageDraw.Draw(expected)
            for part in polygons(shape):
                draw.polygon([(x*ppm,y*ppm) for x,y in part.exterior.coords],fill=255)
                for hole in part.interiors:draw.polygon([(x*ppm,y*ppm) for x,y in hole.coords],fill=0)
            sewn=Image.new("L",size);pen=ImageDraw.Draw(sewn)
            for a,b in lines:
                pen.line([((a[0]+width/2)*ppm,(a[1]+height/2)*ppm),((b[0]+width/2)*ppm,(b[1]+height/2)*ppm)],fill=255,width=max(1,round(.38*ppm)))
            missing=((np.asarray(expected)>0)&(np.asarray(sewn)==0)).astype(np.uint8)
            opened=cv2.morphologyEx(missing,cv2.MORPH_OPEN,np.ones((3,3),np.uint8))
            n,labels,stats,centers=cv2.connectedComponentsWithStats(opened,connectivity=8)
            if n>1:
                selected=1+int(np.argmax(stats[1:,cv2.CC_STAT_AREA]));area=stats[selected,cv2.CC_STAT_AREA]/ppm**2
                if area>=max(.3,shape.area*.005):
                    x,y=centers[selected]/ppm
                    issues.append(Issue("warning","coverage","Khoảng trống lớn trong vùng phủ",region_id,x-width/2,y-height/2,
                        f"Vùng kiểm tra còn khoảng {area:.2f} mm² chưa có đường chỉ theo mô hình sợi 0,38 mm. Xem CAD, kiểm tra mật độ và thêu thử."))
    if not plan.engine_info.get("underlay_separated",False) and (plan.settings.underlay or plan.engine_info.get('unknown_underlay_regions')):
        issues.append(Issue("notice","phase","Kế hoạch này chưa tách nhãn lót/phủ",detail="Chọn kiểu lót riêng của vùng để có dữ liệu pha riêng. Kiểm tra độ phủ là mô phỏng hình học, không dự đoán độ co vải."))
    plan.preflight=issues;plan._preflight_key=key
    return issues


def report(plan):
    return [asdict(issue) for issue in inspect_plan(plan)]
