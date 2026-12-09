"""Explicit dispatch; a selected engine is never silently replaced."""
from __future__ import annotations

from threading import Event

from . import __version__
from .artwork import check_cancel
from .models import Artwork, DigitizeError, Layer, Progress, Settings, StitchPlan


def zigzag_available() -> bool:
    from .zigzag_engine import binary_path
    return binary_path().is_file()


def generate_plan(artwork: Artwork, settings: Settings, *, layers: list[Layer] | None = None,
                  cancel: Event | None = None, progress: Progress | None = None) -> StitchPlan:
    settings.validate()
    check_cancel(cancel)
    if artwork.design_info.get('blend_groups'):
        from .effects import prepare_effects
        if layers is not None:
            from dataclasses import replace
            artwork=replace(artwork,layers=layers)
        artwork=prepare_effects(artwork,settings,cancel)
    for region in artwork.regions:
        region.validate()
    from .object_engine import needed
    if settings.engine=='zigzag' and settings.seam_overlap_mm:
        from copy import deepcopy
        from dataclasses import replace
        from shapely import affinity
        base=replace(settings,seam_overlap_mm=0)
        if not needed(artwork,base):
            from .object_engine import effective_shapes,ordered_regions
            from .zigzag_engine import generate_plan as advanced
            selected=artwork.layers if layers is None else layers
            factor=settings.width_mm/artwork.image.width
            eligible=[r for r in artwork.regions if r.geometry_px.area*factor*factor>=settings.min_area_mm2]
            order=ordered_regions(eligible,selected,False,cancel)
            # ZigZag still applies its own pull compensation. Prepare overlap only.
            shapes,_=effective_shapes(artwork,replace(settings,pull_compensation_mm=0),selected,order,cancel)
            scale=artwork.image.width/settings.width_mm
            prepared=replace(artwork,geometry_edited=True,regions=[
                replace(r,geometry_px=affinity.scale(shapes[r.id],scale,scale,origin=(0,0))) if r.id in shapes else r
                for r in artwork.regions])
            plan=advanced(prepared,base,layers=selected,cancel=cancel,progress=progress)
            plan.artwork=artwork;plan.settings=deepcopy(settings)
            plan.engine_info=dict(plan.engine_info,seam_overlap_mm=settings.seam_overlap_mm)
            return plan
    if needed(artwork,settings):
        from .object_engine import generate_plan as objects
        plan=objects(artwork,settings,layers=layers,cancel=cancel,progress=progress)
        from .preflight import inspect_plan
        plan.preflight=inspect_plan(plan,cancel=cancel)
        return plan
    if settings.engine == "zigzag":
        from .zigzag_engine import generate_plan as advanced
        return advanced(artwork, settings, layers=layers, cancel=cancel, progress=progress)
    if settings.engine == "inkstitch":
        from .inkstitch_engine import generate_plan as inkstitch
        return inkstitch(artwork, settings, layers=layers, cancel=cancel, progress=progress)
    active_ids = {layer.id for layer in (layers if layers is not None else artwork.layers) if layer.enabled}
    incompatible = [r for r in artwork.regions if r.layer_id in active_ids and r.stitch_type not in ("inherit", "tatami")]
    if settings.stitch_mode != "tatami" or incompatible:
        detail = f" Có {len(incompatible)} vùng đang đặt Satin, Run hoặc Tự động." if incompatible else ""
        raise DigitizeError("Tatami gốc cần loại mũi toàn mẫu là Tatami và các vùng là Tatami hoặc Theo thiết lập chung."
                            + detail + " Chọn Ink/Stitch hoặc ZigZag để dùng các loại mũi khác.")
    from .stitches import generate_plan as native
    plan = native(artwork, settings, layers=layers, cancel=cancel, progress=progress)
    plan.engine_info = {"id": "native", "name": "Tatami cơ bản", "version": __version__}
    return plan
