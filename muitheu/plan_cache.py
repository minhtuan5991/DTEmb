"""Bounded, thread-safe reuse of exact Ink/Stitch batch inputs within a session."""
from collections import OrderedDict
from hashlib import sha256
from threading import Lock
from dataclasses import asdict


def _stable(value):
    if isinstance(value,bool) or value is None:return value
    if isinstance(value,(int,float)):return float(value)
    if isinstance(value,dict):return tuple((key,_stable(value[key])) for key in sorted(value))
    if isinstance(value,(list,tuple)):return tuple(_stable(item) for item in value)
    return value


def command_signature(artwork,settings,layers):
    """Ignore thread display metadata; include every geometric/planning input."""
    info={k:v for k,v in artwork.design_info.items() if k not in ('colorways','active_colorway','fabric_color')}
    digest=sha256(repr(_stable((settings.to_dict(),artwork.image.size,artwork.routing_version,artwork.geometry_edited,
                       artwork.vector_info,artwork.warnings,info,
                       [(l.id,l.enabled,l.angle_deg) for l in layers]))).encode('utf-8'))
    for region in artwork.regions:
        digest.update(region.geometry_px.wkb)
        digest.update(repr(_stable((region.id,region.layer_id,region.stitch_type,region.angle_deg,asdict(region.style),
                            region.entry_px,region.exit_px,region.satin_rails,region.satin_rungs,
                            region.curves,region.run_paths,region.satin_paths,region.font_underlay))).encode('utf-8'))
    return digest.digest()


class BatchCache:
    def __init__(self, max_bytes=64_000_000, max_entries=128):
        self.max_bytes=max_bytes;self.max_entries=max_entries
        self._items=OrderedDict();self._bytes=0;self._lock=Lock()

    @staticmethod
    def key(data,version):return sha256(version.encode()+b'\0'+data).digest()

    def get(self,key):
        with self._lock:
            value=self._items.get(key)
            if value is not None:self._items.move_to_end(key)
            return value

    def put(self,key,data,diagnostic):
        size=len(data)+len(diagnostic.encode('utf-8'))
        if size>min(8_000_000,self.max_bytes):return
        with self._lock:
            old=self._items.pop(key,None)
            if old:self._bytes-=old[2]
            self._items[key]=(data,diagnostic,size);self._bytes+=size
            while self._bytes>self.max_bytes or len(self._items)>self.max_entries:
                _,removed=self._items.popitem(last=False);self._bytes-=removed[2]

    def clear(self):
        with self._lock:self._items.clear();self._bytes=0


INK_BATCH_CACHE=BatchCache()
