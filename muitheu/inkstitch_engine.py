"""Ink/Stitch 3.3 adapter through its public, offline command-line interface.

Only generated SVG is sent to the unmodified upstream runtime. Its JSON output
retains absolute, centered coordinates. Temporary object colours preserve region
identity; original thread colours are restored before preview and final export.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import hashlib
import json
from math import hypot, isfinite, floor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from threading import Lock
from xml.etree import ElementTree as ET

import pyembroidery as emb
from shapely import affinity, coverage_is_valid
from shapely.geometry import LineString, box

from .artwork import check_cancel
from .coverage import boundary_deviation, simplify_shared_edges
from .models import Command, DigitizeError, StitchPlan
from .plan_cache import INK_BATCH_CACHE
from .zigzag_engine import _auto_type, _guard_sewn_paths, _normalize, _path_data

VERSION = "3.3.0"
EXPECTED_SHA256 = "81cfcaae81598171b3889c28dd51322e510cf87a6ff81906af36e2ce5c0b3a8f"
SVG_VERSION = 4
PX_PER_MM = 96/25.4
SVG_NS = "http://www.w3.org/2000/svg"
INK_NS = "http://inkstitch.org/namespace"
XLINK_NS = "http://www.w3.org/1999/xlink"
MAX_BYTES = 80_000_000
MAX_COMMANDS = 700_000
PROCESS_TIMEOUT = 240.0
TOTAL_TIMEOUT = 600.0
BOUNDARY_TOLERANCE_MM = .06
BATCH_OBJECTS = 24
MAX_PROCESSES = 3
_SPAWN_LOCK = Lock()


def _condition_shapes(artwork, width, cancel=None):
    """Remove sub-needle pixel stair steps on a shared boundary network.

    Keep the original collection if simplification changes topology or deviates
    by more than 0.06 mm. Independent polygon simplification would create gaps
    at colour boundaries, so it is deliberately not used here.
    """
    scale = width/artwork.image.width
    shapes = [affinity.scale(region.geometry_px, scale, scale, origin=(0,0)) for region in artwork.regions]
    check_cancel(cancel)
    if artwork.geometry_edited or artwork.vector_info.get("direct_geometry"): return shapes
    if not coverage_is_valid(shapes) or any(g.geom_type != "Polygon" for g in shapes): return shapes
    # Keep sub-millimetre details exact. Protect both sides of any rejected arc
    # and retry rather than sacrificing the whole collection's shared seams.
    protected = {i for i,shape in enumerate(shapes) if shape.area < 1}
    for _ in range(3):
        candidate = simplify_shared_edges(shapes, .055, protected)
        rejected = set()
        for i,(source,target) in enumerate(zip(shapes,candidate)):
            check_cancel(cancel)
            if (source.geom_type != target.geom_type or target.is_empty or not target.is_valid
                    or len(source.interiors) != len(target.interiors)
                    or (not source.equals(target) and boundary_deviation(source,target) > BOUNDARY_TOLERANCE_MM)
                    or abs(source.area-target.area) > max(.04,source.area*.03)):
                rejected.add(i)
        if not rejected and coverage_is_valid(candidate): return candidate
        if not rejected or rejected.issubset(protected): break
        protected.update(rejected)
    return shapes


def binary_path():
    return Path(__file__).resolve().parent/"vendor/inkstitch/runtime/bin/inkstitch.exe"


def _fill_bands(shape, angle, spacing, compensation):
    """Bound complex fill graphs while keeping one global row grating.

    Cuts lie halfway between fill rows. Expand the whole region once so shared
    band seams receive no extra compensation or duplicate edge rows.
    """
    vertices=sum(len(p.exterior.coords)+sum(len(r.coords) for r in p.interiors)
                 for p in ([shape] if shape.geom_type=="Polygon" else shape.geoms))
    holes=sum(len(p.interiors) for p in ([shape] if shape.geom_type=="Polygon" else shape.geoms))
    rotated=affinity.rotate(shape,angle,origin=(0,0))
    x0,y0,x1,y1=rotated.bounds
    step=spacing*20
    if (vertices<1200 and holes<=6) or y1-y0<=step:
        return [shape],False
    expanded=shape.buffer(compensation) if compensation else shape
    rotated=affinity.rotate(expanded,angle,origin=(0,0))
    x0,y0,x1,y1=rotated.bounds
    start=floor((y0-spacing/2)/step)*step+spacing/2
    fragments=[]
    while start<y1:
        clipped=rotated.intersection(box(x0-1,start,x1+1,start+step))
        if not clipped.is_empty and clipped.area>.000001:
            fragments.append(affinity.rotate(clipped,-angle,origin=(0,0)))
        start+=step
    return fragments,True


def _satin_path(shape):
    """Two rails and a rung for a simple, unbranched column; never guess holes."""
    if shape.geom_type != "Polygon" or shape.interiors:
        raise DigitizeError("Satin Ink/Stitch cần một dải đơn, không có lỗ. Chia vùng thành cột hoặc chọn Tatami.")
    coords = list(shape.minimum_rotated_rectangle.exterior.coords)
    pairs = [(coords[i], coords[i+1]) for i in (0, 1)]
    a, b = max(pairs, key=lambda pair: hypot(pair[1][0]-pair[0][0], pair[1][1]-pair[0][1]))
    length = hypot(b[0]-a[0], b[1]-a[1])
    if length < .3:
        raise DigitizeError("Vùng quá ngắn để dựng cột Satin. Hãy chọn Tatami.")
    ux, uy = (b[0]-a[0])/length, (b[1]-a[1])/length
    nx, ny = -uy, ux
    projection = [x*ux+y*uy for x, y in coords[:-1]]
    lo, hi = min(projection), max(projection)
    center = shape.centroid
    offset = center.x*nx+center.y*ny
    inset = min(.08, (hi-lo)*.02)
    rail_a, rail_b = [], []
    count = max(3, min(100, int(length/.5)+1))
    for index in range(count):
        t = lo+inset+(hi-lo-2*inset)*index/(count-1)
        x, y = t*ux+offset*nx, t*uy+offset*ny
        cut = shape.intersection(LineString([(x-nx*1000, y-ny*1000), (x+nx*1000, y+ny*1000)]))
        if cut.geom_type != "LineString" or cut.length < .05:
            raise DigitizeError("Vùng Satin có nhánh hoặc bị thắt. Chia nhỏ cột hoặc đổi vùng này sang Tatami.")
        points = sorted((cut.coords[0], cut.coords[-1]), key=lambda point: point[0]*nx+point[1]*ny)
        rail_a.append(points[0]); rail_b.append(points[-1])
    def path(points):
        return "M"+" L".join(f"{x*PX_PER_MM:.6f},{y*PX_PER_MM:.6f}" for x, y in points)
    mid = len(rail_a)//2
    return " ".join((path(rail_a), path(rail_b), path([rail_a[mid], rail_b[mid]])))


def svg_input(artwork, settings, layers, cancel=None):
    base_settings=settings
    height = artwork.height_mm(settings.width_mm)
    shapes = _condition_shapes(artwork, settings.width_mm, cancel)
    by_region = {region.id: shape for region, shape in zip(artwork.regions, shapes)}
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("inkstitch", INK_NS)
    ET.register_namespace("xlink", XLINK_NS)
    root = ET.Element(f"{{{SVG_NS}}}svg", {"width": f"{settings.width_mm:.9f}mm", "height": f"{height:.9f}mm",
                                          "viewBox": f"0 0 {settings.width_mm*PX_PER_MM:.9f} {height*PX_PER_MM:.9f}"})
    metadata = ET.SubElement(root, f"{{{SVG_NS}}}metadata")
    ET.SubElement(metadata, f"{{{INK_NS}}}inkstitch_svg_version").text = str(SVG_VERSION)
    defs = ET.SubElement(root, f"{{{SVG_NS}}}defs")
    ET.SubElement(defs, f"{{{SVG_NS}}}symbol", {"id": "inkstitch_origin"})
    ET.SubElement(root, f"{{{SVG_NS}}}use", {f"{{{XLINK_NS}}}href": "#inkstitch_origin",
                                           "x": f"{settings.width_mm*PX_PER_MM/2:.9f}", "y": f"{height*PX_PER_MM/2:.9f}"})
    mapping, modes, angles = {}, {}, {}
    skipped = 0
    for layer in layers:
        if not layer.enabled:
            continue
        if layer.angle_deg is not None and (isinstance(layer.angle_deg, bool)
                or not isinstance(layer.angle_deg, (int,float)) or not isfinite(layer.angle_deg)
                or not -180 <= layer.angle_deg <= 180):
            raise DigitizeError("Góc riêng của lớp không hợp lệ.")
        for region in artwork.regions:
            if region.layer_id != layer.id:
                continue
            settings=replace(base_settings,**region.style.overrides())
            check_cancel(cancel); region.validate()
            shape = by_region[region.id]
            if shape.area < settings.min_area_mm2:
                skipped += 1
                continue
            mode = settings.stitch_mode if region.stitch_type == "inherit" else region.stitch_type
            mode = _auto_type(shape) if mode == "auto" else mode
            angle = region.angle_deg if region.angle_deg is not None else layer.angle_deg if layer.angle_deg is not None else settings.angle_deg
            modes[region.id], angles[region.id] = mode, angle
            fragments,expanded=(_fill_bands(shape,angle,settings.row_spacing_mm,settings.pull_compensation_mm)
                                if mode=="tatami" else ([shape],False))
            for fragment in fragments:
                check_cancel(cancel)
                if len(mapping)>=15000:raise DigitizeError("Mẫu có quá nhiều phần xử lý. Hãy làm gọn các vùng.")
                color = f"#{len(mapping)+1:06x}"
                mapping[color] = (region.id, layer.id)
                attrs = {"id": f"muitheu_object_{len(mapping)}", "fill-rule": "evenodd",
                         f"{{{INK_NS}}}ties": "0" if settings.lock_stitches else "3",
                         # Temporary colours are region IDs, not physical stops.
                         # Normalize the real >=3 mm trim policy after decoding.
                         f"{{{INK_NS}}}trim_after": "false"}
                def param(name, value):
                    attrs[f"{{{INK_NS}}}{name}"] = str(value).lower()
                if mode == "satin":
                    if region.satin_paths:
                        scale=settings.width_mm/artwork.image.width
                        path_data=' '.join('M'+' L'.join(f'{x*scale*PX_PER_MM:.6f},{y*scale*PX_PER_MM:.6f}' for x,y in points) for points in region.satin_paths)
                    elif region.satin_rails:
                        scale=settings.width_mm/artwork.image.width
                        def rail_path(points):return "M"+" L".join(f"{x*scale*PX_PER_MM:.6f},{y*scale*PX_PER_MM:.6f}" for x,y in points)
                        data_paths=[rail_path(points) for points in region.satin_rails]
                        rungs=region.satin_rungs or [[region.satin_rails[0][len(region.satin_rails[0])//2],region.satin_rails[1][len(region.satin_rails[1])//2]]]
                        # Extend rungs through the rails. Rounding a projected
                        # endpoint can otherwise make it miss a rail by <1µm.
                        for a,b in rungs:
                            length=hypot(b[0]-a[0],b[1]-a[1])
                            if length<1e-6:raise DigitizeError("Đường định hướng Satin quá ngắn.")
                            dx,dy=(b[0]-a[0])/length*.2/scale,(b[1]-a[1])/length*.2/scale
                            data_paths.append(rail_path([(a[0]-dx,a[1]-dy),(b[0]+dx,b[1]+dy)]))
                        path_data=" ".join(data_paths)
                    else:path_data=_satin_path(fragment)
                    attrs.update(d=path_data, fill="none", stroke=color, **{"stroke-width": ".1"})
                    param("satin_column", True); param("zigzag_spacing_mm", settings.satin_spacing_mm)
                    param("max_stitch_length_mm", settings.satin_max_length_mm)
                    param("pull_compensation_mm", settings.pull_compensation_mm)
                    param("center_walk_underlay", settings.underlay); param("contour_underlay", settings.underlay)
                    param("zigzag_underlay", settings.underlay)
                    if region.satin_paths and region.style.underlay_mode=='font':
                        for key in ('center_walk_underlay','contour_underlay','zigzag_underlay'):param(key,region.font_underlay.get(key,False))
                        param('center_walk_underlay_stitch_length_mm',1.2)
                    param("short_stitch_distance_mm",region.style.satin_shortening_mm)
                    param("short_stitch_inset",region.style.satin_shortening_percent)
                else:
                    attrs["d"] = _path_data(affinity.scale(fragment, PX_PER_MM, PX_PER_MM, origin=(0, 0)))
                    if mode == "run":
                        attrs.update(fill="none", stroke=color, **{"stroke-width": ".1"})
                        if region.run_paths:
                            scale=settings.width_mm/artwork.image.width
                            attrs["d"]=" ".join("M"+" L".join(f"{x*scale*PX_PER_MM:.6f},{y*scale*PX_PER_MM:.6f}" for x,y in points) for points in region.run_paths)
                        param("stroke_method", "manual_stitch" if region.run_paths else "running_stitch")
                        param("running_stitch_length_mm", settings.stitch_length_mm)
                    else:
                        attrs.update(fill=color, stroke="none")
                        param("fill_method", "tatami_fill"); param("angle", angle)
                        param("row_spacing_mm", settings.row_spacing_mm)
                        param("max_stitch_length_mm", settings.stitch_length_mm)
                        param("running_stitch_length_mm", min(2, settings.stitch_length_mm))
                        param("expand_mm", 0 if expanded else settings.pull_compensation_mm)
                        param("underpath", settings.connector_policy == "short")
                        param("fill_underlay", settings.underlay)
                        param("fill_underlay_inset_mm", .25)
                        param("fill_underlay_row_spacing_mm", max(1.2, settings.row_spacing_mm*3))
                ET.SubElement(root, f"{{{SVG_NS}}}path", attrs)
    if not mapping:
        raise DigitizeError("Không còn vùng có thể thêu. Bật một lớp hoặc giảm ngưỡng bỏ vùng nhỏ.")
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if len(data) > MAX_BYTES:
        raise DigitizeError("Hình học vượt giới hạn xử lý Ink/Stitch.")
    return data, mapping, modes, angles, skipped


def _run(exe, source, output, cancel=None, timeout=PROCESS_TIMEOUT, progress=None):
    check_cancel(cancel)
    env = os.environ.copy()
    env.update(INKSTITCH_OFFLINE_SCRIPT="true", PYINSTALLER_RESET_ENVIRONMENT="1")
    for name in ("PYTHONPATH", "PYTHONHOME", "INKSTITCH_LOGLEVEL", "QT_PLUGIN_PATH"):
        env.pop(name, None)
    process = None
    started = time.monotonic()
    last_update = started
    error_path = source.with_suffix(".stderr.log")
    try:
        with output.open("wb") as out, error_path.open("wb") as err:
            # PyInstaller changes the Windows DLL search path for the Qt host.
            # The independently frozen Ink/Stitch runtime must load its own DLLs.
            frozen_windows = os.name == "nt" and getattr(sys, "frozen", False)
            with _SPAWN_LOCK:
                check_cancel(cancel)
                if frozen_windows:
                    import ctypes
                    ctypes.windll.kernel32.SetDllDirectoryW(None)
                try:
                    process = subprocess.Popen([str(exe), "--extension=output", "--format=json", str(source)],
                                               stdout=out, stderr=err, cwd=exe.parent.parent, env=env,
                                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                finally:
                    if frozen_windows:
                        ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
            while process.poll() is None:
                check_cancel(cancel)
                now = time.monotonic()
                if progress and now-last_update >= 15:
                    progress(40, f"Ink/Stitch đang tạo mũi · {int(now-started)} giây…")
                    last_update = now
                if time.monotonic()-started > timeout:
                    raise DigitizeError("Ink/Stitch quá thời gian xử lý. Hãy giảm chi tiết hoặc kích thước mẫu.")
                if output.stat().st_size > MAX_BYTES or error_path.stat().st_size > MAX_BYTES:
                    raise DigitizeError("Đầu ra Ink/Stitch vượt giới hạn 80 MB.")
                if cancel is None:
                    time.sleep(.05)
                else:
                    cancel.wait(.05)
        check_cancel(cancel)
        diagnostic = error_path.read_text(encoding="utf-8", errors="replace")
        if process.returncode or not output.stat().st_size:
            raise DigitizeError("Ink/Stitch không tạo được đường mũi. "+diagnostic.strip()[-900:])
        return diagnostic
    finally:
        if process is not None and process.poll() is None:
            process.kill(); process.wait(timeout=10)


def _run_batches(exe, data, folder, cancel=None, progress=None):
    root = ET.fromstring(data)
    paths = root.findall(f"{{{SVG_NS}}}path")
    chunks = [paths[i:i+BATCH_OBJECTS] for i in range(0,len(paths),BATCH_OBJECTS)]
    outputs = []; jobs = [];hits=0;diagnostics=[]
    for index,chunk in enumerate(chunks):
        document = deepcopy(root)
        for node in document.findall(f"{{{SVG_NS}}}path"): document.remove(node)
        document.extend(deepcopy(chunk))
        source,output=folder/f"regions-{index}.svg",folder/f"plan-{index}.json"
        payload=ET.tostring(document,encoding="utf-8",xml_declaration=True)
        key=INK_BATCH_CACHE.key(payload,f'{EXPECTED_SHA256}:{SVG_VERSION}')
        cached=INK_BATCH_CACHE.get(key)
        outputs.append(output)
        if cached is not None:
            check_cancel(cancel);output.write_bytes(cached[0]);diagnostics.append(cached[1]);hits+=1
        else:
            source.write_bytes(payload);jobs.append((source,output,key))
    # Each batch keeps the same physical origin. Only scheduling is parallel;
    # decoded plans are joined in the original layer/region order below.
    from threading import Event
    stopped=Event()
    class BatchCancel:
        def is_set(self):return stopped.is_set() or (cancel is not None and cancel.is_set())
        def wait(self,seconds):stopped.wait(seconds)
    shared=BatchCancel()
    if not jobs:
        if progress:progress(80,f'Đã giữ lại {hits}/{len(chunks)} nhóm mũi không đổi.')
        return outputs,"\n".join(dict.fromkeys(d for d in diagnostics if d.strip())),{'hits':hits,'misses':0}
    try:
        with ThreadPoolExecutor(max_workers=min(MAX_PROCESSES,len(jobs))) as pool:
            def compute(source,output,key):
                diagnostic=_run(exe,source,output,shared)
                payload=output.read_bytes()
                # Never cache partial, cancelled or malformed output.
                json.loads(payload);check_cancel(shared)
                INK_BATCH_CACHE.put(key,payload,diagnostic)
                return diagnostic
            futures={pool.submit(compute,source,output,key) for source,output,key in jobs}
            pending=set(futures);started=time.monotonic();last_update=started
            try:
                while pending:
                    check_cancel(shared)
                    done,pending=wait(pending,timeout=.1,return_when=FIRST_COMPLETED)
                    for future in done:diagnostics.append(future.result())
                    now=time.monotonic()
                    if now-started>TOTAL_TIMEOUT:
                        raise DigitizeError("Ink/Stitch vượt 10 phút. Hãy làm gọn các vùng hoặc giảm kích thước mẫu.")
                    if progress and (done or now-last_update>=15):
                        completed=hits+len(futures)-len(pending)
                        progress(40+int(completed/len(chunks)*40),
                                 f"Ink/Stitch · {completed}/{len(chunks)} nhóm · giữ {hits} nhóm · {int(now-started)} giây…")
                        last_update=now
                    if sum(p.stat().st_size for p in outputs if p.exists())>MAX_BYTES:
                        raise DigitizeError("Tổng kế hoạch Ink/Stitch vượt 80 MB.")
            except BaseException:
                stopped.set()
                for future in pending:future.cancel()
                raise
    finally:stopped.set()
    return outputs,"\n".join(dict.fromkeys(d for d in diagnostics if d.strip())),{'hits':hits,'misses':len(jobs)}


def generate_plan(artwork, settings, *, layers=None, cancel=None, progress=None):
    settings = deepcopy(settings); settings.validate(); check_cancel(cancel)
    selected = deepcopy(artwork.layers if layers is None else layers)
    height = artwork.height_mm(settings.width_mm)
    if settings.width_mm > settings.hoop_width_mm+1e-6 or height > settings.hoop_height_mm+1e-6:
        raise DigitizeError("Mẫu vượt khung thêu. Chọn khung lớn hơn hoặc giảm kích thước.")
    exe = binary_path()
    if not exe.is_file():
        raise DigitizeError("Thiếu Ink/Stitch đi kèm. Hãy giải nén đầy đủ bản portable.")
    origin = json.loads((exe.parents[2]/"ORIGIN.json").read_text(encoding="utf-8"))
    with exe.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != EXPECTED_SHA256 or origin["binary_sha256"] != EXPECTED_SHA256 or origin["version"] != VERSION:
        raise DigitizeError("Ink/Stitch không khớp phiên bản đã kiểm tra. Hãy giải nén lại bản portable.")
    if progress: progress(25, "Đang chuẩn bị vùng, góc và đường nối Ink/Stitch…")
    data, mapping, modes, angles, skipped = svg_input(artwork, settings, selected, cancel)
    with tempfile.TemporaryDirectory(prefix="muitheu-inkstitch-") as tmp:
        folder = Path(tmp)
        if progress: progress(40, "Ink/Stitch đang tạo mũi…")
        outputs,diagnostic,cache_stats = _run_batches(exe,data,folder,cancel,progress)
        try:
            patterns = [emb.read_json(str(output)) for output in outputs]
        except Exception as exc:
            raise DigitizeError("Không đọc được kế hoạch Ink/Stitch.") from exc
    if sum(len(pattern.stitches) for pattern in patterns) > MAX_COMMANDS:
        raise DigitizeError("Mẫu vượt 700.000 lệnh. Giảm kích thước hoặc mật độ.")
    if any(not pattern.threadlist for pattern in patterns):
        raise DigitizeError("Ink/Stitch không trả về lớp màu nào.")
    moves = []
    for pattern in patterns:
        block=0
        for index, (x, y, flag) in enumerate(pattern.stitches):
            if index % 500 == 0: check_cancel(cancel)
            if not isfinite(x) or not isfinite(y) or max(abs(x), abs(y)) > 10000:
                raise DigitizeError("Ink/Stitch trả về tọa độ không hợp lệ.")
            kind = flag & emb.COMMAND_MASK
            if kind == emb.COLOR_CHANGE:
                block += 1
                continue
            if kind == emb.END:continue
            if block >= len(pattern.threadlist):
                raise DigitizeError("Ink/Stitch trả về số khối màu không nhất quán.")
            key = pattern.threadlist[block].hex_color().lower()
            if key not in mapping:
                raise DigitizeError("Không đối chiếu được vùng nguồn với đường mũi Ink/Stitch.")
            region_id, layer_id = mapping[key]
            names = {emb.STITCH: "stitch", emb.JUMP: "jump", emb.TRIM: "trim"}
            if kind not in names:
                raise DigitizeError("Ink/Stitch trả về lệnh chưa hỗ trợ; chưa cho xuất để tránh mất lệnh.")
            moves.append(Command(round(x/10, 1), round(y/10, 1), names[kind], layer_id, region_id))
    if moves:
        last=moves[-1]
        moves.append(Command(last.x,last.y,"end",last.layer_id,last.region_id))
    moves, guarded = _guard_sewn_paths(moves, artwork, settings, modes, cancel, force_trim=True,
                                     boundary_tolerance=BOUNDARY_TOLERANCE_MM)
    configs={r.id:replace(settings,**r.style.overrides()) for r in artwork.regions}
    commands, used, splits = _normalize(moves, settings, selected, modes, cancel,region_settings=configs)
    if not used:
        raise DigitizeError("Ink/Stitch không còn mũi có thể thêu.")
    if any(c.kind == "stitch" and (abs(c.x)>settings.hoop_width_mm/2+.1 or abs(c.y)>settings.hoop_height_mm/2+.1) for c in commands):
        raise DigitizeError("Mũi sau bù co vượt khung; hãy chọn khung lớn hơn.")
    warnings = list(artwork.warnings)
    if skipped: warnings.append(f"Đã bỏ {skipped} vùng nhỏ hơn {settings.min_area_mm2:g} mm².")
    if guarded: warnings.append(f"Đã cắt và nhảy {guarded} đoạn vượt biên vùng để tránh thêu xuyên lỗ.")
    if splits: warnings.append(f"Đã chia {splits} mũi dài theo giới hạn đã chọn.")
    if diagnostic.strip(): warnings.append("Ink/Stitch: "+diagnostic.strip()[:400])
    if progress: progress(90, "Đang dựng xem trước từ kế hoạch Ink/Stitch…")
    return StitchPlan(artwork, settings, commands, used, warnings, skipped,
                      {"id": "inkstitch", "name": "Ink/Stitch", "version": VERSION, "sha256": digest,
                       "region_stitch_types": modes, "region_angles": angles, "underpath": settings.connector_policy == "short",
                       "underlay_separated": False, "guarded_connections": guarded,
                       "batches":len(patterns), "max_parallel_processes":MAX_PROCESSES,
                       "batch_cache":cache_stats,
                       "source_regions":len(modes),"fill_fragments":len(mapping),
                       "boundary_tolerance_mm": BOUNDARY_TOLERANCE_MM if not artwork.vector_info.get("direct_geometry") else 0,
                       "coordinate_units": "mm, +x right, +y down, source centered"})
