"""Editable lettering groups, colorways, local export profiles and batch jobs."""
from __future__ import annotations

from copy import deepcopy
import csv,json,os,re,string,tempfile,unicodedata
from io import StringIO
from dataclasses import asdict,dataclass,field,replace
from pathlib import Path
from uuid import uuid4

from PIL import Image,ImageDraw
from shapely import affinity

from .artwork import check_cancel,load_artwork
from .engines import generate_plan
from .export import FORMATS,export_bundle,safe_name
from .lettering import TextSpec,layout_text,_transform_region
from .models import Artwork,Cancelled,DigitizeError,Layer,Settings
from .project import load_project


def text_spec(artwork,settings,group):
    try:spec=TextSpec(**group['spec']);factor=settings.width_mm/group['reference_width_mm']
    except (KeyError,TypeError,ZeroDivisionError) as exc:raise DigitizeError('Thông tin nhóm chữ trong dự án không hợp lệ.') from exc
    color=next((l.color for l in artwork.layers if l.id==group.get('layer_id')),spec.color)
    return replace(spec,size_mm=spec.size_mm*factor,tracking_mm=spec.tracking_mm*factor,x_mm=spec.x_mm*factor,y_mm=spec.y_mm*factor,color=color)


def blank_artwork(width=200,height=200):
    if not 10<=width<=500 or not 10<=height<=500:raise DigitizeError('Khổ mẫu chữ phải từ 10 đến 500 mm.')
    image=Image.new('RGBA',(1000,round(1000*height/width)))
    if image.height>1400:image=Image.new('RGBA',(round(1400*width/height),1400))
    return Artwork(None,'Mẫu chữ mới',image,image.size,(0,0,*image.size),[],[],routing_version=2,geometry_edited=True,
                   vector_info={'kind':'generated-lettering','direct_geometry':True,'width_mm':width,'height_mm':height})


def apply_lettering(artwork,settings,spec,*,group_id=None,target_layer_id=None):
    """One pure transaction. Preserve source raster, other objects and styles."""
    spec.validate();info=deepcopy(artwork.design_info);groups=info.get('lettering',[])
    if not isinstance(groups,list) or len(groups)>=80 and group_id is None:raise DigitizeError('Mẫu hỗ trợ tối đa 80 nhóm chữ.')
    previous=next((g for g in groups if g.get('id')==group_id),None)
    layers=[replace(l) for l in artwork.layers]
    target_layer_id=previous.get('layer_id') if previous else target_layer_id
    layer=next((l for l in layers if l.id==target_layer_id),None)
    own_layer=bool(previous and previous.get('own_layer'))
    previous_ids=set(previous.get('region_ids',[])) if previous else set()
    shared=bool(layer and any(r.layer_id==layer.id and r.id not in previous_ids for r in artwork.regions))
    if layer is None or (layer.color.lower()!=spec.color.lower() and (not own_layer or shared)):
        if len(layers)>=16:raise DigitizeError('Đã đủ 16 lớp chỉ; chọn lớp có cùng màu hoặc giảm số lớp trước.')
        layer=Layer('letter-'+uuid4().hex[:12],spec.color,'Chữ '+str(len(groups)+1));layers.append(layer);own_layer=True
    elif own_layer:layer.color=spec.color
    regions,warnings,group_id=layout_text(spec,layer_id=layer.id,group_id=group_id)
    height=artwork.height_mm(settings.width_mm)
    for r in regions:
        x0,y0,x1,y1=r.geometry_px.bounds
        if r.satin_paths:
            points=[p for path in r.satin_paths for p in path]
            x0=min(x0,min(p[0] for p in points));y0=min(y0,min(p[1] for p in points));x1=max(x1,max(p[0] for p in points));y1=max(y1,max(p[1] for p in points))
        if x0<-.01 or y0<-.01 or x1>settings.width_mm+.01 or y1>height+.01:
            raise DigitizeError(f'Chữ vượt khổ mẫu {settings.width_mm:g} × {height:g} mm. Giảm cỡ, khoảng cách hoặc đổi vị trí/khổ mẫu.')
    px_per_mm=artwork.image.width/settings.width_mm
    regions=[_transform_region(r,px_per_mm,0,(0,0),0,0) for r in regions]
    removed=set(previous.get('region_ids',[])) if previous else set()
    kept=[r for r in artwork.regions if r.id not in removed]
    block={'id':group_id,'spec':asdict(spec),'region_ids':[r.id for r in regions],'layer_id':layer.id,
           'own_layer':own_layer,'reference_width_mm':settings.width_mm}
    info['lettering']=[block if g.get('id')==group_id else g for g in groups] if previous else [*groups,block]
    result=replace(artwork,regions=[*kept,*regions],layers=layers,geometry_edited=True,design_info=info)
    if len(result.regions)>5000:raise DigitizeError('Chữ làm mẫu vượt giới hạn 5.000 vùng.')
    if artwork.vector_info.get('kind')=='generated-lettering':
        from .object_ops import polygons
        image=Image.new('RGBA',artwork.image.size);draw=ImageDraw.Draw(image)
        for layer in layers:
            for r in result.regions:
                if r.layer_id!=layer.id:continue
                for part in polygons(r.geometry_px):
                    draw.polygon(list(part.exterior.coords),fill=layer.color)
                    for hole in part.interiors:draw.polygon(list(hole.coords),fill=(0,0,0,0))
        result.image=image
    return result,replace(settings,colors=len(layers),engine='inkstitch'),warnings,group_id


def save_colorway(artwork,layers,name,fabric_color='#fcfbf5',*,way_id=None):
    name=str(name).strip()
    if not name or len(name)>80:raise DigitizeError('Tên phối màu cần từ 1 đến 80 ký tự.')
    if not re.fullmatch(r'#[0-9a-fA-F]{6}',fabric_color):raise DigitizeError('Màu vải không hợp lệ.')
    info=deepcopy(artwork.design_info);ways=info.get('colorways',[])
    if not isinstance(ways,list) or len(ways)>=40 and way_id is None:raise DigitizeError('Mẫu hỗ trợ tối đa 40 phối màu.')
    way={'id':way_id or 'way-'+uuid4().hex[:12],'name':name,'fabric_color':fabric_color,
         'threads':{l.id:{'color':l.color,'name':l.name,'code':l.code} for l in layers}}
    info['colorways']=[w for w in ways if w.get('id')!=way['id']]+[way]
    info['fabric_color']=fabric_color;info['active_colorway']=way['id']
    return replace(artwork,layers=[replace(l) for l in layers],design_info=info),way


def apply_colorway(artwork,layers,way):
    if not isinstance(way,dict) or not isinstance(way.get('threads'),dict):raise DigitizeError('Phối màu không hợp lệ.')
    updated=[]
    for layer in layers:
        item=way['threads'].get(layer.id,{})
        color=item.get('color',layer.color)
        if not re.fullmatch(r'#[0-9a-fA-F]{6}',str(color)):raise DigitizeError('Màu chỉ trong phối màu không hợp lệ.')
        updated.append(replace(layer,color=color,name=str(item.get('name',layer.name))[:120],code=str(item.get('code',layer.code))[:80]))
    fabric=way.get('fabric_color','#fcfbf5')
    if not re.fullmatch(r'#[0-9a-fA-F]{6}',str(fabric)):raise DigitizeError('Màu vải không hợp lệ.')
    info=deepcopy(artwork.design_info);info['fabric_color']=fabric;info['active_colorway']=way.get('id','')
    return replace(artwork,layers=updated,design_info=info),updated


def format_fields(pattern,values):
    if not isinstance(pattern,str) or len(pattern)>300:raise DigitizeError('Mẫu đặt tên/nội dung quá dài.')
    try:
        for _,key,fmt,conv in string.Formatter().parse(pattern):
            if key is not None and (key not in values or fmt or conv or not re.fullmatch(r'\w+',key)):
                raise DigitizeError('Trường mẫu không hợp lệ hoặc thiếu dữ liệu: '+str(key))
        return pattern.format_map(values)
    except (ValueError,KeyError) as exc:raise DigitizeError('Kiểm tra dấu ngoặc và tên cột trong mẫu nội dung.') from exc


def read_names_csv(path):
    path=Path(path)
    if path.stat().st_size>2_000_000:raise DigitizeError('CSV lớn hơn giới hạn 2 MB.')
    try:text=path.read_text(encoding='utf-8-sig')
    except UnicodeError as exc:raise DigitizeError('Lưu CSV ở dạng UTF-8 để giữ dấu tiếng Việt.') from exc
    try:delimiter=csv.Sniffer().sniff(text[:8192],delimiters=',;\t').delimiter
    except csv.Error:delimiter=','
    reader=csv.DictReader(StringIO(text),delimiter=delimiter)
    headers=[str(h).strip() for h in reader.fieldnames or []]
    if not headers or len(set(headers))!=len(headers) or any(not re.fullmatch(r'\w+',h) for h in headers):
        raise DigitizeError('CSV cần tên cột duy nhất, dùng chữ/số/gạch dưới, ví dụ name,number.')
    rows=[]
    for index,row in enumerate(reader,2):
        if None in row:raise DigitizeError(f'CSV dòng {index} có nhiều ô hơn tiêu đề.')
        values={h:unicodedata.normalize('NFC',str(v or '').strip()) for h,v in zip(headers,row.values())}
        if not any(values.values()):continue
        if any(len(v)>300 for v in values.values()):raise DigitizeError(f'CSV dòng {index} có ô dài quá 300 ký tự.')
        rows.append(values)
        if len(rows)>500:raise DigitizeError('Mỗi lượt nhận tối đa 500 dòng tên.')
    if not rows:raise DigitizeError('CSV không có dòng dữ liệu.')
    return headers,rows


@dataclass(frozen=True)
class ExportProfile:
    name:str='Xưởng mặc định'
    formats:tuple=('dst','pes')
    directory:str=''
    naming:str='{source}_{width}mm'

    def validate(self):
        if not self.name.strip() or len(self.name)>80:raise DigitizeError('Tên hồ sơ không hợp lệ.')
        if not self.formats or len(set(self.formats))!=len(self.formats) or any(f not in FORMATS for f in self.formats):raise DigitizeError('Chọn định dạng xuất hợp lệ.')
        if len(self.directory)>1000:raise DigitizeError('Đường dẫn hồ sơ quá dài.')
        if not self.naming.strip():raise DigitizeError('Nhập mẫu đặt tên file.')
        format_fields(self.naming,dict(source='Mau',width='80',colorway='Hien_tai',row='1',name='MINH',number='07'))


def profiles_path():return Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'.local/share')))/'DTEmb/export-profiles.json'


def load_profiles(path=None):
    explicit=path is not None
    path=Path(path) if explicit else profiles_path()
    if not explicit and not path.exists():
        legacy=path.parent.parent/'MuiTheu/export-profiles.json'
        if legacy.exists():path=legacy
    if not path.exists():return [ExportProfile()]
    try:
        if path.stat().st_size>1_000_000:raise ValueError('large')
        data=json.loads(path.read_text(encoding='utf-8'));profiles=[ExportProfile(**dict(row,formats=tuple(row['formats']))) for row in data]
        if not 1<=len(profiles)<=40:raise ValueError('count')
        for p in profiles:p.validate()
        return profiles
    except Exception as exc:raise DigitizeError('Chưa đọc được hồ sơ xuất đã lưu; kiểm tra '+str(path)) from exc


def save_profiles(profiles,path=None):
    if not 1<=len(profiles)<=40:raise DigitizeError('Lưu từ 1 đến 40 hồ sơ xuất. Sửa hồ sơ đã có hoặc bỏ hồ sơ không dùng.')
    for profile in profiles:profile.validate()
    path=Path(path) if path else profiles_path();path.parent.mkdir(parents=True,exist_ok=True)
    handle,temp=tempfile.mkstemp(prefix='.profiles-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(handle,'w',encoding='utf-8') as stream:json.dump([asdict(p) for p in profiles],stream,ensure_ascii=False,indent=2)
        os.replace(temp,path)
    finally:Path(temp).unlink(missing_ok=True)


@dataclass
class BatchRequest:
    directory:Path
    settings:Settings
    artwork:Artwork|None=None
    sources:list=field(default_factory=list)
    widths:list=field(default_factory=list)
    formats:tuple=('dst','pes')
    naming:str='{source}_{width}mm'
    csv_rows:list=field(default_factory=list)
    text_templates:dict=field(default_factory=dict)
    all_colorways:bool=False
    overwrite:bool=False
    continue_errors:bool=True


def run_batch(request:BatchRequest,*,cancel=None,progress=None):
    """Sequential jobs with per-bundle atomic output and a durable manifest."""
    request.settings.validate()
    if not request.artwork and not request.sources:raise DigitizeError('Chọn mẫu hiện tại hoặc ít nhất một file đầu vào.')
    widths=request.widths or [None];rows=request.csv_rows or [{}]
    if any(type(w) not in (int,float) or not 5<=w<=500 for w in widths if w is not None):raise DigitizeError('Các size phải từ 5 đến 500 mm.')
    if not request.formats or any(f not in FORMATS for f in request.formats):raise DigitizeError('Định dạng xuất không hợp lệ.')
    if request.csv_rows and not request.text_templates:raise DigitizeError('Chọn nhóm chữ và mẫu nội dung để thay tên từ CSV.')
    destination=Path(request.directory);destination.mkdir(parents=True,exist_ok=True)
    sources=[None] if request.artwork is not None else request.sources
    records=[];seen=set();sequence=0
    manifest=destination/('batch-'+uuid4().hex[:10]+'.json')
    def write_manifest():
        temporary=manifest.with_suffix('.json.tmp')
        temporary.write_text(json.dumps({'version':1,'completed':sum(r['status']=='ok' for r in records),'jobs':records},ensure_ascii=False,indent=2),encoding='utf-8')
        os.replace(temporary,manifest)
    try:
        for source in sources:
            check_cancel(cancel)
            try:
                if source is None:art=deepcopy(request.artwork);cfg=deepcopy(request.settings)
                elif Path(source).suffix.lower()=='.muitheu':art,cfg=load_project(source)
                else:
                    art=load_artwork(Path(source),request.settings.colors,cancel)
                    cfg=replace(request.settings,width_mm=art.vector_info.get('width_mm',request.settings.width_mm),colors=len(art.layers))
            except Cancelled:raise
            except Exception as exc:
                sequence+=1;records.append({'job':sequence,'source':str(source),'status':'error','message':str(exc),'files':[]});write_manifest()
                if request.continue_errors:continue
                raise
            ways=art.design_info.get('colorways',[]) if request.all_colorways else []
            ways=ways or [None]
            if len(sources)*len(widths)*len(rows)*len(ways)>1000:raise DigitizeError('Một lượt xuất tối đa 1.000 mẫu.')
            for row_index,row in enumerate(rows,1):
                for width in widths:
                    for way in ways:
                        check_cancel(cancel);sequence+=1;label=art.source_name
                        record={'job':sequence,'source':label,'row':row_index,'width_mm':width or cfg.width_mm,'colorway':way.get('name','') if way else '', 'status':'pending','files':[]}
                        try:
                            current=deepcopy(art);options=deepcopy(cfg)
                            context={**row,'source':label,'width':f'{width or cfg.width_mm:g}','colorway':way.get('name','Hien_tai') if way else 'Hien_tai','row':str(row_index)}
                            if request.csv_rows:
                                for group_id,template in request.text_templates.items():
                                    group=next((g for g in current.design_info.get('lettering',[]) if g.get('id')==group_id),None)
                                    if group is None:raise DigitizeError('Mẫu không có nhóm chữ đã chọn cho CSV.')
                                    spec=replace(text_spec(current,options,group),text=format_fields(template,context))
                                    current,options,_,_=apply_lettering(current,options,spec,group_id=group_id)
                            if way is not None:current,_=apply_colorway(current,current.layers,way)
                            if width is not None:options=replace(options,width_mm=width)
                            stem=safe_name(format_fields(request.naming,context))
                            key=unicodedata.normalize('NFC',stem).casefold()
                            if key in seen:raise DigitizeError('Tên đầu ra trùng trong lượt xuất: '+stem+'. Thêm {row}, {name}, {width} hoặc {colorway}.')
                            seen.add(key);record['stem']=stem
                            if progress:progress(5,f'Mẫu {sequence} · {label} · dòng {row_index} · {options.width_mm:g} mm…')
                            plan=generate_plan(current,options,layers=current.layers,cancel=cancel,progress=lambda p,m:progress(p,f'Mẫu {sequence} · {m}') if progress else None)
                            files=export_bundle(plan,destination,formats=request.formats,overwrite=request.overwrite,cancel=cancel,stem_override=stem)
                            record.update(status='ok',stitches=plan.stitch_count,files=[str(p) for p in files],warnings=plan.warnings)
                        except Cancelled:record.update(status='cancelled');records.append(record);write_manifest();raise
                        except Exception as exc:
                            record.update(status='error',message=str(exc));records.append(record);write_manifest()
                            if not request.continue_errors:raise DigitizeError(f'Mẫu {sequence}: {exc}') from exc
                            continue
                        records.append(record);write_manifest()
    finally:
        if records:write_manifest()
    if progress:progress(100,f"Đã xuất {sum(r['status']=='ok' for r in records)}/{len(records)} mẫu.")
    return {'manifest':str(manifest),'jobs':records}
