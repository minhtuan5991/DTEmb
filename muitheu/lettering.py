"""Lay out licensed, pre-digitized font geometry from the bundled Ink/Stitch data.

This module reads the public SVG/font.json data format. It does not load or
copy the upstream GPL lettering implementation; stitching stays in the CLI.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass,replace
from functools import lru_cache
from io import StringIO
import json,lzma
from math import cos,sin,radians,isfinite
from pathlib import Path
import re,unicodedata
from uuid import uuid4
from xml.etree import ElementTree as ET

from shapely import affinity
from shapely.geometry import LineString,Point
from shapely.ops import unary_union,nearest_points
from svgelements import SVG,Shape,Path as SvgPath,Matrix

from .models import DigitizeError,Region,RegionStyle
from .object_ops import satin_geometry,sample_path,translate_region,polygons
from .vector_import import path_rings,filled_geometry

SVG_NS='http://www.w3.org/2000/svg'
INK_NS='http://inkstitch.org/namespace'
LABEL='{http://www.inkscape.org/namespaces/inkscape}label'
FONT_IDS=('glacial_tiny','excalibur_KOR','montecarlo','neon_blinking')
MM_PER_PX=25.4/96


def font_root():return Path(__file__).resolve().parent/'vendor/inkstitch/runtime/fonts/src'


@lru_cache(maxsize=8)
def metadata(font_id):
    if font_id not in FONT_IDS:raise DigitizeError('Font chưa được kiểm tra trong DTEmb.')
    folder=font_root()/font_id
    try:
        data=json.loads(lzma.decompress((folder/'font.json.xz').read_bytes()).decode('utf-8-sig'))
        license_text=(folder/'LICENSE').read_text(encoding='utf-8-sig')
    except (OSError,ValueError) as exc:raise DigitizeError('Thiếu dữ liệu font đi kèm: '+font_id) from exc
    if not ('SIL Open Font License' in data.get('font_license','') or data.get('font_license')=='Public Domain') or not license_text:
        raise DigitizeError('Font thiếu thông tin giấy phép đã kiểm tra.')
    return data


def catalog():
    return [(key,metadata(key)) for key in FONT_IDS]


@dataclass(frozen=True)
class TextSpec:
    text:str='MINH 07'
    font_id:str='glacial_tiny'
    size_mm:float=6
    tracking_mm:float=0
    line_spacing:float=1.2
    curve_deg:float=0
    x_mm:float=5
    y_mm:float=5
    color:str='#285b4b'
    allow_outside_recommendation:bool=False

    def validate(self):
        if not isinstance(self.text,str) or not self.text.strip() or len(self.text)>300:
            raise DigitizeError('Nhập từ 1 đến 300 ký tự, tối đa 5 dòng.')
        if self.text.count('\n')>4 or any(unicodedata.category(c).startswith('C') and c!='\n' for c in self.text):
            raise DigitizeError('Nội dung chữ có ký tự điều khiển hoặc quá nhiều dòng.')
        for key,lo,hi in (('size_mm',2,100),('tracking_mm',-1,20),('line_spacing',.8,3),('curve_deg',-160,160),('x_mm',0,500),('y_mm',0,500)):
            value=getattr(self,key)
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not isfinite(value) or not lo<=value<=hi:
                raise DigitizeError('Thông số chữ không hợp lệ: '+key)
        if not re.fullmatch(r'#[0-9a-fA-F]{6}',self.color):raise DigitizeError('Màu chữ không hợp lệ.')
        data=metadata(self.font_id)
        chars=set(unicodedata.normalize('NFC',self.text))-{' ','\n'}
        missing=chars-set(data.get('glyphs',[]))
        if missing:raise DigitizeError(f"Font {data['name']} thiếu ký tự: {''.join(sorted(missing))}. Chọn font khác; dấu tiếng Việt không bị tự bỏ.")
        lo,hi=data['size']*data.get('min_scale',1),data['size']*data.get('max_scale',1)
        if not lo-1e-6<=self.size_mm<=hi+1e-6 and not self.allow_outside_recommendation:
            raise DigitizeError(f"Cỡ khuyến nghị của {data['name']}: {lo:g}–{hi:g} mm. Chọn cỡ trong khoảng hoặc bật cho phép ngoài khuyến nghị để thêu thử.")
        if self.curve_deg and '\n' in self.text:raise DigitizeError('Chữ cong hiện nhận một dòng. Đặt góc cong về 0 cho nhiều dòng.')


@lru_cache(maxsize=8)
def _font_document(font_id):
    folder=font_root()/font_id
    files=sorted(folder.glob('ltr*.svg.xz'))
    if not files:files=sorted(folder.glob('*.svg.xz'))
    if not files:raise DigitizeError('Thiếu SVG font: '+font_id)
    root=ET.fromstring(lzma.decompress(files[0].read_bytes()))
    parents={child:parent for parent in root.iter() for child in parent}
    glyphs={unicodedata.normalize('NFC',g.get(LABEL,'')[11:]):g for g in root.iter(f'{{{SVG_NS}}}g') if g.get(LABEL,'').startswith('GlyphLayer-')}
    baseline=None
    for node in root.iter():
        if node.tag.endswith('guide') and node.get(LABEL)=='baseline':
            view=[float(v) for v in root.get('viewBox','0 0 100 100').split()]
            baseline=view[1]+view[3]-float(node.get('position','0,0').split(',')[1]);break
    return root,parents,glyphs,baseline


def _glyph_shapes(font_id,char):
    root,parents,glyphs,baseline=_font_document(font_id)
    if char not in glyphs:raise DigitizeError('Dữ liệu glyph không có ký tự: '+char)
    target=glyphs[char];view=root.get('viewBox','0 0 100 100').replace(',',' ').split()
    document=ET.Element(f'{{{SVG_NS}}}svg',{'viewBox':' '.join(view),'width':view[2],'height':view[3]})
    for defs in root.findall(f'{{{SVG_NS}}}defs'):document.append(deepcopy(defs))
    ancestors=[];node=target
    while node is not root:ancestors.append(node);node=parents[node]
    container=document
    for ancestor in reversed(ancestors):
        clone=deepcopy(ancestor) if ancestor is target else ET.Element(ancestor.tag,ancestor.attrib)
        clone.set('display','inline');styles=[item for item in clone.get('style','').split(';') if item and not item.strip().startswith('display:')]
        clone.set('style',';'.join(styles));container.append(clone);container=clone
    try:svg=SVG.parse(StringIO(ET.tostring(document,encoding='unicode')))
    except Exception as exc:raise DigitizeError('Không đọc được hình học font cho '+char) from exc
    result=[]
    for element in svg.elements():
        if not isinstance(element,Shape):continue
        path=SvgPath(element);path.reify();rings=path_rings(path,.035)
        if not rings:continue
        values=element.values
        params={key.rsplit('}',1)[-1].split(':')[-1]:value for key,value in values.items() if INK_NS in key or key.startswith('inkstitch:')}
        # svgelements keeps XML custom attributes in the source attributes too.
        raw=values.get('attributes',{})
        if isinstance(raw,dict):params.update({key.rsplit('}',1)[-1].split(':')[-1]:value for key,value in raw.items() if INK_NS in key or key.startswith('inkstitch:')})
        mode='satin' if str(params.get('satin_column','')).lower()=='true' else 'run' if element.fill.value is None else 'tatami'
        result.append((mode,rings,params))
    if not result:raise DigitizeError('Glyph không có đường thêu: '+char)
    return result,baseline


def _rails(rings):
    rings=[list(points) for points in rings]
    for points in rings:
        if len(points)>3 and Point(points[0]).distance(Point(points[-1]))<1e-6:points[-1]=points[0]
    if len(rings)<2:raise DigitizeError('Cột chữ chỉ có một nét; font này cần cơ chế chưa hỗ trợ.')
    lines=[LineString(points) for points in rings]
    choices=[]
    for i,a in enumerate(lines):
        for j,b in enumerate(lines[i+1:],i+1):
            if a.crosses(b):continue
            others=[k for k in range(len(lines)) if k not in (i,j)]
            if others and not all(lines[k].distance(a)<.08 and lines[k].distance(b)<.08 for k in others):continue
            choices.append((a.length+b.length,i,j,others))
    if not choices:raise DigitizeError('Chưa nhận diện được hai biên của cột chữ. Chọn font khác.')
    _,i,j,others=max(choices);a=list(rings[i]);b=list(rings[j]);orientations=[]
    for other in (b,list(reversed(b))):
        try:satin_geometry([a,other])
        except DigitizeError:continue
        aa,bb=LineString(a),LineString(other)
        cost=sum(aa.interpolate(t,normalized=True).distance(bb.interpolate(t,normalized=True)) for t in (0,.2,.4,.6,.8,1))
        orientations.append((cost,other))
    if not orientations:raise DigitizeError('Hai biên cột chữ không tạo được mảng hợp lệ.')
    rails=[a,min(orientations,key=lambda item:item[0])[1]]
    rungs=[]
    for k in others:
        rung=[]
        for rail in (LineString(rails[0]),LineString(rails[1])):
            point=nearest_points(rail,lines[k])[0];rung.append((point.x,point.y))
        rungs.append(rung)
    return rails,rungs


def _style(params,mode):
    enabled=lambda key:str(params.get(key,'false')).lower()=='true'
    underlay='edge_zigzag' if enabled('zigzag_underlay') else 'edge' if enabled('contour_underlay') else 'center' if enabled('center_walk_underlay') else 'none'
    def bounded(key,default,lo,hi):
        try:return max(lo,min(hi,float(params.get(key,default))))
        except (TypeError,ValueError):return default
    return RegionStyle(min_area_mm2=.005,satin_spacing_mm=bounded('zigzag_spacing_mm',.4,.2,2) if mode=='satin' else None,
        stitch_length_mm=bounded('running_stitch_length_mm',2,.5,8),pull_compensation_mm=0,
        underlay_mode='font' if mode=='satin' else 'none',underlay_inset_mm=.15,
        satin_shortening_mm=bounded('short_stitch_distance_mm',.25,0,2),trim_jumps=True)


@lru_cache(maxsize=1024)
def glyph(font_id,char):
    shapes,baseline=_glyph_shapes(font_id,char);out=[]
    all_paths=[points for _,rings,_ in shapes for points in rings]
    for mode,rings,params in shapes:
        if mode=='satin':
            # Keep all original rail/rung subpaths, including split corners,
            # closed loops and crossings in pre-digitized glyphs. Rebuilding
            # them as a simple two-sided polygon would damage e/r/8.
            try:rails,rungs=_rails(rings);shape=satin_geometry(rails)
            except DigitizeError:
                pair=sorted(rings,key=lambda p:LineString(p).length,reverse=True)[:2]
                closed=[len(p)>3 and Point(p[0]).distance(Point(p[-1]))<1e-5 for p in pair]
                shape=filled_geometry(pair,'evenodd') if all(closed) else filled_geometry([[*pair[0],*reversed(pair[1])]])
                # Selection/preflight approximation only. The original complete
                # paths above, rather than this outline, generate the needles.
                shape=shape.union(unary_union([LineString(p).buffer(.025) for p in pair]))
            native={key:str(params.get(key,'false')).lower()=='true' for key in ('center_walk_underlay','contour_underlay','zigzag_underlay')}
            region=Region('glyph','text',shape,stitch_type='satin',style=_style(params,mode),satin_paths=rings,font_underlay=native)
        elif mode=='run':
            shape=unary_union([LineString(path).buffer(.35) for path in rings])
            region=Region('glyph','text',shape,stitch_type='run',style=_style(params,mode),run_paths=rings)
        else:
            shape=filled_geometry(rings)
            if shape.is_empty:continue
            region=Region('glyph','text',shape,stitch_type='tatami',style=_style(params,mode))
        out.append(region)
    if not out:raise DigitizeError('Ký tự không có vùng tạo mũi: '+char)
    bounds=unary_union([LineString(points) for points in all_paths]).bounds
    return tuple(out),bounds,baseline


def _transform_region(region,scale,angle,origin,dx,dy):
    def transform(shape):return affinity.translate(affinity.rotate(affinity.scale(shape,scale,scale,origin=(0,0)),angle,origin=origin),dx,dy)
    def points(path):return [tuple(transform(Point(p)).coords[0]) for p in path]
    return replace(region,geometry_px=transform(region.geometry_px),satin_rails=[points(p) for p in region.satin_rails] if region.satin_rails else None,
        satin_rungs=[points(p) for p in region.satin_rungs],run_paths=[points(p) for p in region.run_paths] if region.run_paths else None,
        satin_paths=[points(p) for p in region.satin_paths] if region.satin_paths else None)


def layout_text(spec:TextSpec,*,layer_id='text',group_id=None):
    spec.validate();data=metadata(spec.font_id);factor=MM_PER_PX*spec.size_mm/data['size']
    baseline=_font_document(spec.font_id)[3]
    if baseline is None:baseline=glyph(spec.font_id,'H')[1][3]
    group_id=group_id or 'text-'+uuid4().hex[:12];result=[];warnings=[]
    for line_number,line in enumerate(unicodedata.normalize('NFC',spec.text).split('\n')):
        cursor=0.;previous='';line_objects=[]
        for char in line:
            if char==' ':cursor+=data.get('horiz_adv_x_space',20)*factor;previous='';continue
            regions,bounds,_=glyph(spec.font_id,char)
            kern=data.get('kerning_pairs',{}).get(previous+' '+char,data.get('kerning_pairs',{}).get(previous+char,0))
            cursor-=float(kern)*factor
            offset=cursor-bounds[0]*factor
            for region in regions:
                moved=_transform_region(region,factor,0,(0,0),offset,-baseline*factor)
                line_objects.append((moved,cursor+(bounds[2]-bounds[0])*factor/2))
            advance=data.get('horiz_adv_x',{}).get(char,data.get('horiz_adv_x_default',(bounds[2]-bounds[0])))
            cursor+=max(.05,float(advance)*factor)+spec.tracking_mm;previous=char
        if spec.curve_deg and line_objects:
            sweep=radians(spec.curve_deg);radius=max(cursor,.1)/sweep
            for region,center in line_objects:
                angle=(center-cursor/2)/radius
                rotated=_transform_region(region,1,angle*180/3.141592653589793,(center,0),radius*sin(angle)-center,radius*(1-cos(angle)))
                result.append(rotated)
        else:
            for region,_ in line_objects:result.append(translate_region(region,0,line_number*data.get('leading',data['size']/MM_PER_PX)*factor*spec.line_spacing))
    if not result:raise DigitizeError('Nội dung chỉ có khoảng trắng.')
    # Running-stitch font strokes describe curves, not literal needle points.
    # Remove flattening/zero-length nodes and resample the physical line.
    for i,region in enumerate(result):
        if not region.run_paths:continue
        paths=[];limit=max(.25,(region.style.stitch_length_mm or 2)-.15)
        for path in region.run_paths:
            line=LineString(path).simplify(.04,preserve_topology=False)
            if line.is_empty or line.length<.001:continue
            paths.append(sample_path(list(line.coords),limit))
        if not paths:raise DigitizeError('Font có nét chạy không đủ chiều dài để tạo mũi. Chọn font khác cho nội dung này.')
        result[i]=replace(region,run_paths=paths)
    bounds=unary_union([r.geometry_px for r in result]).bounds
    result=[replace(translate_region(r,spec.x_mm-bounds[0],spec.y_mm-bounds[1]),id=f'{group_id}-{i}',layer_id=layer_id) for i,r in enumerate(result)]
    if len(result)>1800:raise DigitizeError('Chữ tạo quá nhiều cột; rút ngắn nội dung.')
    lo,hi=data['size']*data.get('min_scale',1),data['size']*data.get('max_scale',1)
    if not lo<=spec.size_mm<=hi:warnings.append(f"Cỡ font {spec.size_mm:g} mm ngoài khuyến nghị {lo:g}–{hi:g} mm; cần thêu thử.")
    if spec.font_id=='glacial_tiny':warnings.append('Font Tiny cần kim/chỉ phù hợp chữ nhỏ; kiểm tra nét và mũi khóa trên vải.')
    return result,warnings,group_id
