"""Preserve the machine grid when pyembroidery 1.5.1 writes VP3 blocks.

The upstream writer truncates the design center and each color block offset
separately. Odd extents can therefore shift a later block by 0.1 mm. Give only
the VP3 header conservative, integer-centered bounds; needle coordinates and
the normalized command stream are untouched. No library globals are patched.
"""
from math import ceil, floor

from pyembroidery import EmbPattern, Vp3Writer


class _IntegerCenteredBounds:
    def __init__(self, pattern):
        self.pattern = pattern

    def __getattr__(self, name):
        return getattr(self.pattern, name)

    def bounds(self):
        x0, y0, x1, y1 = self.pattern.bounds()
        x0, y0, x1, y1 = floor(x0), floor(y0), ceil(x1), ceil(y1)
        if (x0+x1) % 2:
            x1 += 1
        if (y0+y1) % 2:
            y1 += 1
        return x0, y0, x1, y1


class _Writer:
    def __getattr__(self, name):
        return getattr(Vp3Writer, name)

    def write(self, pattern, stream, settings=None):
        Vp3Writer.write(_IntegerCenteredBounds(pattern), stream, settings)


def write_vp3(pattern, stream, settings=None):
    EmbPattern.write_embroidery(_Writer(), pattern, stream, settings)
