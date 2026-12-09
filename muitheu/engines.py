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
