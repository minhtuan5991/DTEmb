from __future__ import annotations

from io import BytesIO
from math import ceil, hypot
from threading import Event

from PIL import Image, ImageColor, ImageDraw

from .artwork import check_cancel
from .models import StitchPlan


def preview_bounds(plan: StitchPlan) -> tuple[float, float, float, float]:
    """Physical rectangle of the preview, including raised edges/pull compensation."""
    width = plan.settings.width_mm
    height = plan.artwork.height_mm(width)
    bounds = (-width / 2, -height / 2, width / 2, height / 2)
    if getattr(plan.settings, "engine", "native") == "zigzag":
        x0, y0, x1, y1 = plan.bounds
        margin = .22  # Strand radius/antialiasing, not a change to needle coordinates.
        bounds = (min(bounds[0], x0-margin), min(bounds[1], y0-margin),
                  max(bounds[2], x1+margin), max(bounds[3], y1+margin))
    return bounds


class StitchRenderer:
    """Incremental shaded strands from the actual needle stream, also for replay.

    A 0.38 mm display strand approximates 40 wt coverage. It is a lighting
    illustration, not a fabric deformation or stitch quality prediction.
    """
    THREAD_MM = .38

    def __init__(self, plan: StitchPlan, pixels_per_mm=13, *, style="thread", show_jumps=False):
        self.bounds = preview_bounds(plan)
        x0, y0, x1, y1 = self.bounds
        self.ppm = min(pixels_per_mm, 2200/max(x1-x0, y1-y0))
        self.size = (max(1, round((x1-x0)*self.ppm)), max(1, round((y1-y0)*self.ppm)))
        self.supersample = 2 if style == "thread" else 1
        self.scale = self.ppm*self.supersample
        self.image = Image.new("RGBA", tuple(v*self.supersample for v in self.size))
        self.draw = ImageDraw.Draw(self.image)
        self.colors = {layer.id: ImageColor.getrgb(layer.color) for layer in plan.layers}
        self.previous = (0., 0.)
        self.style, self.show_jumps = style, show_jumps

    def _line(self, a, b, color, width, caps=False):
        width = max(1, round(width))
        self.draw.line((a, b), fill=color, width=width)
        if caps and width > 1:
            radius = (width-1)/2
            for x, y in (a, b):
                self.draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=color)

    def command(self, command):
        x0, y0, _, _ = self.bounds
        start = ((self.previous[0]-x0)*self.scale, (self.previous[1]-y0)*self.scale)
        end = ((command.x-x0)*self.scale, (command.y-y0)*self.scale)
        dx, dy = end[0]-start[0], end[1]-start[1]
        length = hypot(dx, dy)
        if command.kind == "stitch":
            rgb = self.colors[command.layer_id]
            if self.style == "cad":
                self._line(start, end, rgb+(255,), 1)
            else:
                width = self.THREAD_MM*self.scale
                nx, ny = (-dy/max(length, 1e-8), dx/max(length, 1e-8))
                # Choose the side facing the same global light, even when the
                # sewing direction reverses on the following Tatami row.
                if -nx-ny < 0:
                    nx, ny = -nx, -ny
                strength = .10+.07*abs((dx-dy)/max(length*1.414, 1e-8))
                shade = tuple(round(v*.64) for v in rgb)+(255,)
                base = tuple(round(v*.93) for v in rgb)+(255,)
                light = tuple(round(v+(255-v)*strength) for v in rgb)+(255,)
                self._line(start, end, shade, width, caps=True)
                self._line(start, end, base, width*.76, caps=True)
                offset = width*.14
                a = (start[0]+nx*offset, start[1]+ny*offset)
                b = (end[0]+nx*offset, end[1]+ny*offset)
                self._line(a, b, light, width*.26)
                # Fine, deterministic ply marks. No random surface fill hides
                # gaps, skipped regions, jumps, or missing machine stitches.
                if length > width*1.5:
                    tx, ty = dx/length, dy/length
                    steps = max(1, ceil(length/(self.scale*.36)))
                    twist = tuple(round(v*.86) for v in rgb)+(255,)
                    for i in range(1, steps):
                        t = i/steps
                        cx, cy = start[0]+dx*t, start[1]+dy*t
                        self._line((cx-nx*width*.18-tx*width*.13, cy-ny*width*.18-ty*width*.13),
                                   (cx+nx*width*.18+tx*width*.13, cy+ny*width*.18+ty*width*.13),
                                   twist, self.supersample*.45)
        elif command.kind == "jump" and self.show_jumps and length:
            steps = max(1, ceil(length/(5*self.supersample)))
            for i in range(0, steps, 2):
                a, b = i/steps, min(1, (i+1)/steps)
                self._line((start[0]+a*dx, start[1]+a*dy), (start[0]+b*dx, start[1]+b*dy),
                           (189, 75, 44, 210), self.supersample)
        self.previous = (command.x, command.y)

    def snapshot(self):
        return self.image.resize(self.size, Image.Resampling.LANCZOS) if self.supersample > 1 else self.image.copy()


def render_preview(plan: StitchPlan, *, pixels_per_mm: float = 13,
                   show_jumps: bool = False, cancel: Event | None = None, style="thread") -> Image.Image:
    """Render the machine command list, with transparent fabric/holes."""
    renderer = StitchRenderer(plan, pixels_per_mm, style=style, show_jumps=show_jumps)
    for i, command in enumerate(plan.commands):
        if i % 250 == 0:
            check_cancel(cancel)
        renderer.command(command)
    check_cancel(cancel)
    return renderer.snapshot()


def png_bytes(image: Image.Image) -> bytes:
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()

