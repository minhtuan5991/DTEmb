"""Build original lettering, colorway, CSV and two-color effect release fixtures."""
from dataclasses import replace
import json,os,sys,time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))

from PIL import Image,ImageDraw
from PySide6.QtWidgets import QApplication
from shapely.geometry import box,Point
from muitheu import __version__
from muitheu.models import Artwork,Layer,Region,Settings
from muitheu.lettering import TextSpec
from muitheu.productivity import (apply_lettering,apply_colorway,blank_artwork,save_colorway,BatchRequest,run_batch)
from muitheu.product_ui import LetteringDialog,ColorwaysDialog,BatchDialog
from muitheu.effects import create_blend,BlendSpec
from muitheu.effects_ui import BlendDialog
from muitheu.engines import generate_plan
from muitheu.export import export_bundle
from muitheu.project import save_project
from muitheu.theme import configure_app
from muitheu.ui import MainWindow


def make_examples():
    folder=ROOT/'examples/productivity';folder.mkdir(parents=True,exist_ok=True)
    cfg=Settings(engine='inkstitch',width_mm=100,hoop_width_mm=130,hoop_height_mm=180,trim_jumps=True,lock_stitches=True,connector_policy='short')
    art,cfg,_,name_id=apply_lettering(blank_artwork(100,50),cfg,TextSpec(text='MINH'))
    thread=art.layers[0].id
    art,cfg,_,number_id=apply_lettering(art,cfg,TextSpec(text='07',y_mm=17,size_mm=8),target_layer_id=thread)
    art,cfg,_,_=apply_lettering(art,cfg,TextSpec(text='SAIGON',x_mm=30,y_mm=26,curve_deg=55),target_layer_id=thread)
    art.source_name='Chữ thêu và phối màu'
    art,first=save_colorway(art,art.layers,'Rêu trên kem','#fcfbf5')
    art,_=save_colorway(art,[replace(l,color='#e8a14c',code='Mã chỉ tự chọn') for l in art.layers],'Cam trên navy','#182e28')
    art,layers=apply_colorway(art,art.layers,first)
    save_project(folder/'Chu_theu_va_phoi_mau.muitheu',art,cfg,layers)
    (folder/'Danh_sach_ten.csv').write_text('name,number\nMINH,07\nJANE,08\n',encoding='utf-8-sig')
    vn,vcfg,_,_=apply_lettering(blank_artwork(200,120),replace(cfg,width_mm=200,hoop_width_mm=200,hoop_height_mm=200),TextSpec(text='Đặng Ánh',font_id='montecarlo',size_mm=35))
    vn.source_name='Chữ tiếng Việt';save_project(folder/'Chu_tieng_Viet.muitheu',vn,vcfg,vn.layers)
    shape=box(40,40,460,360).difference(Point(250,200).buffer(60))
    image=Image.new('RGBA',(500,400));draw=ImageDraw.Draw(image);draw.polygon(list(shape.exterior.coords),fill='#285b4b')
    for ring in shape.interiors:draw.polygon(list(ring.coords),fill=(0,0,0,0))
    source=Artwork(None,'Phối hai màu thử nghiệm',image,image.size,(0,0,500,400),[Layer('a','#285b4b','Xanh rêu')],[Region('base','a',shape)],routing_version=2)
    effect,ecfg,eid=create_blend(source,replace(cfg,width_mm=100),'base','#eb9b38',BlendSpec(underlay=True))
    save_project(folder/'Phoi_hai_mau_thu_nghiem.muitheu',effect,ecfg,effect.layers)
    return art,cfg,vn,vcfg,effect,ecfg,name_id,number_id


def wait(app,condition,timeout=80):
    deadline=time.monotonic()+timeout
    while not condition() and time.monotonic()<deadline:app.processEvents();time.sleep(.02)
    assert condition(),'UI preview timed out'


def main():
    art,cfg,vn,vcfg,effect,ecfg,name_id,number_id=make_examples()
    docs=ROOT/'docs';out=ROOT/'examples/productivity/output';out.mkdir(parents=True,exist_ok=True)
    receipt={'version':__version__,'checks':{}}
    for key,current,options in (('lettering',art,cfg),('vietnamese',vn,vcfg),('blend',effect,ecfg)):
        plan=generate_plan(current,options,layers=current.layers)
        files=export_bundle(plan,out/key,formats=('dst','pes','exp','jef','vp3'),overwrite=True)
        report=json.loads(next(p for p in files if p.name.endswith('_report.json')).read_text(encoding='utf-8'))
        assert all(r['coordinates_match'] for r in report['readback'].values())
        receipt['checks'][key]={'stitches':plan.stitch_count,'jumps':plan.jump_count,'color_changes':plan.color_changes,'readback':report['readback']}
        print(key,plan.stitch_count,'all five formats ok',flush=True)
    batch=run_batch(BatchRequest(out/'batch',cfg,art,widths=[80,100],formats=('dst','pes'),naming='{row}_{name}_{width}mm',csv_rows=[{'name':'MINH','number':'07'},{'name':'JANE','number':'08'}],text_templates={name_id:'{name}',number_id:'{number}'},overwrite=True))
    assert len(batch['jobs'])==4 and all(r['status']=='ok' for r in batch['jobs'])
    receipt['batch']={'jobs':len(batch['jobs']),'all_ok':True,'manifest':batch['manifest']}
    app=QApplication([]);configure_app(app)
    window=MainWindow(ROOT/'examples/productivity/Chu_theu_va_phoi_mau.muitheu',demo=False);window.resize(1440,900);window.show()
    wait(app,lambda:window.plan is not None)
    for width,height in ((1440,900),(1024,740)):
        window.resize(width,height);app.processEvents();window.grab().save(str(docs/f'productivity-{__version__}-{width}.png'))
    window.resize(1440,900);app.processEvents()
    dialog=LetteringDialog(art,cfg,art.design_info['lettering'][0],window);dialog.show();wait(app,lambda:dialog.apply_button.isEnabled())
    dialog.grab().save(str(docs/f'lettering-{__version__}.png'));dialog.reject();app.processEvents()
    dialog=ColorwaysDialog(art,art.layers,window.plan,window);dialog.show();wait(app,lambda:hasattr(dialog,'preview_image'))
    dialog.grab().save(str(docs/f'colorways-{__version__}.png'));dialog.reject();app.processEvents()
    dialog=BatchDialog(art,cfg,window);dialog.show()
    for tab in range(dialog.tabs.count()):
        dialog.tabs.setCurrentIndex(tab);app.processEvents();dialog.grab().save(str(docs/f'batch-{__version__}-{tab}.png'))
    dialog.reject();app.processEvents()
    group=effect.design_info['blend_groups'][0];dialog=BlendDialog(effect,ecfg,group['region_ids'][0],group,window);dialog.show();wait(app,lambda:dialog.apply_button.isEnabled())
    dialog.grab().save(str(docs/f'blend-{__version__}.png'));dialog.reject();app.processEvents()
    (docs/f'productivity-{__version__}.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    window.dirty=False;window.close()
    print('Productivity example and UI checks passed',flush=True)


if __name__=='__main__':main()
