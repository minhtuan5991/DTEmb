"""Selection units and one-step translation of geometry plus editable text anchors."""
from copy import deepcopy
from dataclasses import replace

from PIL import Image,ImageDraw

from .models import DigitizeError
from .object_ops import polygons,translate_region


def selection_unit(artwork,region_id):
    group=next((g for g in artwork.design_info.get('lettering',[]) if region_id in g.get('region_ids',[])),None)
    available={r.id for r in artwork.regions}
    return [key for key in group['region_ids'] if key in available] if group else [region_id]


def expand_selection(artwork,ids):
    result=[]
    for key in ids:
        for member in selection_unit(artwork,key):
            if member not in result:result.append(member)
    return result


def region_bounds(region):
    x0,y0,x1,y1=region.geometry_px.bounds
    points=[p for path in (region.satin_paths or []) for p in path]
    if points:
        x0=min(x0,min(p[0] for p in points));y0=min(y0,min(p[1] for p in points))
        x1=max(x1,max(p[0] for p in points));y1=max(y1,max(p[1] for p in points))
    return x0,y0,x1,y1


def selection_bounds(regions):
    boxes=[region_bounds(r) for r in regions]
    return min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)


def clamped_delta(artwork,regions,dx,dy):
    x0,y0,x1,y1=selection_bounds(regions)
    return max(-x0,min(artwork.image.width-x1,dx)),max(-y0,min(artwork.image.height-y1,dy))


def refresh_generated_image(artwork):
    if artwork.vector_info.get('kind')!='generated-lettering':return artwork
    image=Image.new('RGBA',artwork.image.size);draw=ImageDraw.Draw(image)
    for layer in artwork.layers:
        for region in artwork.regions:
            if region.layer_id!=layer.id:continue
            for part in polygons(region.geometry_px):
                draw.polygon(list(part.exterior.coords),fill=layer.color)
                for hole in part.interiors:draw.polygon(list(hole.coords),fill=(0,0,0,0))
    return replace(artwork,image=image)


def translate_selection(artwork,ids,dx,dy):
    ids=expand_selection(artwork,ids);selected=[r for r in artwork.regions if r.id in ids]
    if not selected:return artwork,[]
    if any(set(ids)&set(g.get('region_ids',[])) for g in artwork.design_info.get('blend_groups',[])):
        raise DigitizeError('Khôi phục vùng gốc trong công cụ phối màu trước khi dịch vùng hiệu ứng.')
    dx,dy=clamped_delta(artwork,selected,dx,dy)
    if abs(dx)+abs(dy)<1e-8:return artwork,ids
    regions=[translate_region(r,dx,dy) if r.id in ids else r for r in artwork.regions]
    info=deepcopy(artwork.design_info)
    for group in info.get('lettering',[]):
        if set(ids)&set(group.get('region_ids',[])):
            factor=group['reference_width_mm']/artwork.image.width
            group['spec']['x_mm']+=dx*factor;group['spec']['y_mm']+=dy*factor
    return refresh_generated_image(replace(artwork,regions=regions,geometry_edited=True,design_info=info)),ids
