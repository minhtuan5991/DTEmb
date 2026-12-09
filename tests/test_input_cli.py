import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image

from muitheu.artwork import load_artwork
from muitheu.samples import holes


ROOT = Path(__file__).resolve().parents[1]


def test_main_import_lossless_webp_keeps_white_and_holes(tmp_path):
    path = tmp_path / "Vùng rỗng và trắng.webp"
    holes().save(path, lossless=True)
    art = load_artwork(path, 2)
    assert {layer.color for layer in art.layers} == {"#285b4b", "#ffffff"}
    assert len(art.regions) == 3
    assert sum(len(r.geometry_px.interiors) for r in art.regions) == 2


def test_main_import_jpeg_applies_exif_orientation(tmp_path):
    path = tmp_path / "Có hướng.jpg"
    image = Image.new("RGB", (40, 20), "white")
    exif = image.getexif()
    exif[274] = 6
    image.save(path, exif=exif)
    art = load_artwork(path, 1)
    assert art.original_size == (20, 40)
    assert art.image.size == (20, 40)
    assert art.layers[0].color == "#ffffff"


def cli(*args):
    return subprocess.run([sys.executable, "-m", "muitheu", *map(str, args)], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8", timeout=90,
                          env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})


def test_cli_advanced_generates_all_formats_and_pdf(tmp_path):
    result = cli("examples/Chu_O_trong_va_trang.png", "--cli", "--colors", 2,
                 "--engine", "zigzag", "--stitch-mode", "run", "--output", tmp_path,
                 "--format", "dst", "pes", "exp", "jef", "vp3")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["engine"]["id"] == "zigzag"
    assert report["stitches"] > 0
    assert {".dst", ".pes", ".exp", ".jef", ".vp3", ".pdf"} <= {Path(p).suffix for p in report["files"]}


def test_cli_applies_native_compensation(tmp_path):
    result = cli("examples/Huy_hieu_Saigon.png", "--cli", "--engine", "native",
                 "--pull-comp", .2, "--output", tmp_path)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["engine"]["id"] == "native"
    assert report["stitches"] > 0


def test_cli_fabric_uses_advanced_engine(tmp_path):
    result = cli("examples/Chu_O_trong_va_trang.png", "--cli", "--colors", 2,
                 "--fabric", "cotton", "--output", tmp_path)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["engine"]["id"] == "inkstitch"
