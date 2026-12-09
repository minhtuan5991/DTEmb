from dataclasses import replace

from PIL import Image
from shapely import affinity
from shapely.geometry import box

from muitheu.engines import generate_plan
from muitheu.models import Artwork,Layer,Region,Settings
from muitheu.plan_cache import BatchCache,INK_BATCH_CACHE


def test_cache_is_bounded_and_keeps_diagnostics():
    cache=BatchCache(max_bytes=10,max_entries=2)
    cache.put(b'a',b'123','warn');cache.put(b'b',b'12','')
    assert cache.get(b'a')[:2]==(b'123','warn')
    cache.put(b'c',b'1234','')
    assert cache.get(b'b') is None and cache.get(b'a') is None
    assert cache.get(b'c')[0]==b'1234'
    cache.put(b'large',b'0'*11,'');assert cache.get(b'large') is None


def test_exact_batch_reuse_preserves_needles_and_only_rebuilds_changed_chunk(monkeypatch):
    import muitheu.inkstitch_engine as engine
    layer=Layer('a','#285b4b','Rêu')
    regions=[Region(f'r{i}',layer.id,box(5+(i%13)*28,5+(i//13)*50,20+(i%13)*28,30+(i//13)*50)) for i in range(26)]
    art=Artwork(None,'Cache test',Image.new('RGBA',(400,130)),(400,130),(0,0,400,130),[layer],regions,
                vector_info={'direct_geometry':True,'width_mm':80,'height_mm':26})
    cfg=Settings(width_mm=80,engine='inkstitch',stitch_mode='run',hoop_width_mm=100,hoop_height_mm=100)
    calls=[];original=engine._run
    def counted(*args,**kwargs):calls.append(args[1].name);return original(*args,**kwargs)
    monkeypatch.setattr(engine,'_run',counted);INK_BATCH_CACHE.clear()
    first=generate_plan(art,cfg)
    assert len(calls)==2 and first.engine_info['batch_cache']=={'hits':0,'misses':2}
    again=generate_plan(art,cfg)
    assert again.commands==first.commands and len(calls)==2
    assert again.engine_info['batch_cache']=={'hits':2,'misses':0}
    changed=replace(art,regions=[replace(regions[0],geometry_px=affinity.translate(regions[0].geometry_px,1,0)),*regions[1:]])
    updated=generate_plan(changed,cfg)
    assert len(calls)==3 and updated.engine_info['batch_cache']=={'hits':1,'misses':1}
    def needles(plan,key):return [(c.x,c.y) for c in plan.commands if c.kind=='stitch' and c.region_id==key]
    assert needles(first,'r25')==needles(updated,'r25') and needles(first,'r0')!=needles(updated,'r0')
    INK_BATCH_CACHE.clear()
