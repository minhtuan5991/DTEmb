"""Procedural, original test PNGs. These are input artwork, not generated stitch previews."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _font(size: int, bold: bool = True):
    for path in (["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf"] if bold else ["C:/Windows/Fonts/arial.ttf"]):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def badge() -> Image.Image:
    image = Image.new("RGBA", (640, 720), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.fontmode = "1"
    navy, gold, cream, green = "#1d3740", "#d3ab60", "#fff8e7", "#35755b"
    shield = [(70, 60), (570, 60), (570, 390), (543, 475), (480, 553), (320, 660), (160, 553), (97, 475), (70, 390)]
    draw.polygon(shield, fill=gold)
    draw.polygon([(91, 82), (549, 82), (549, 387), (523, 464), (465, 536), (320, 634), (175, 536), (117, 464), (91, 387)], fill=navy)
    draw.polygon([(112, 103), (528, 103), (528, 382), (505, 451), (450, 517), (320, 605), (190, 517), (135, 451), (112, 382)], fill=cream)
    draw.rectangle((112, 103, 528, 208), fill=navy)
    draw.text((320, 153), "SAIGON FC", fill=cream, font=_font(55), anchor="mm")
    draw.polygon([(112, 350), (230, 236), (295, 304), (361, 225), (528, 376), (505, 451), (450, 517), (320, 605), (190, 517), (135, 451)], fill=green)
    draw.ellipse((249, 270, 391, 412), fill=navy)
    draw.ellipse((257, 278, 383, 404), fill=cream)
    draw.polygon([(320, 304), (346, 323), (336, 352), (304, 352), (294, 323)], fill=navy)
    draw.line([(320, 279), (320, 304)], fill=navy, width=6)
    draw.line([(260, 324), (294, 323)], fill=navy, width=6)
    draw.line([(346, 323), (380, 324)], fill=navy, width=6)
    draw.line([(304, 352), (283, 387)], fill=navy, width=6)
    draw.line([(336, 352), (357, 387)], fill=navy, width=6)
    draw.rectangle((136, 437, 504, 501), fill=gold)
    draw.text((320, 467), "MINH 07", fill=navy, font=_font(48), anchor="mm")
    draw.text((320, 552), "2026", fill=cream, font=_font(35), anchor="mm")
    return image


def holes() -> Image.Image:
    image = Image.new("RGBA", (600, 340), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((35, 40, 265, 300), fill="#285b4b")
    draw.ellipse((93, 98, 207, 242), fill=(0, 0, 0, 0))
    draw.ellipse((335, 40, 565, 300), fill="#285b4b")
    draw.ellipse((393, 98, 507, 242), fill="#ffffff")
    return image


def write_samples(directory: str | Path) -> list[Path]:
    destination = Path(directory)
    destination.mkdir(parents=True, exist_ok=True)
    files = [destination / "Huy_hieu_Saigon.png", destination / "Chu_O_trong_va_trang.png"]
    badge().save(files[0])
    holes().save(files[1])
    return files

