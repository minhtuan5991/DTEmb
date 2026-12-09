from dataclasses import replace
from io import BytesIO
from threading import Event
from xml.etree import ElementTree as ET

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader
from shapely import coverage_is_valid
from shapely.geometry import Point

from muitheu.models import Cancelled, DigitizeError, Settings
from muitheu.project import load_project, save_project
from muitheu.samples import badge, holes
from muitheu.stitches import generate_plan
from muitheu.vector_export import export_vector_bundle, svg_bytes
from muitheu.vectorize import VectorSettings, vectorize_image


@pytest.fixture(scope="module")
def vector_badge():
    return vectorize_image(badge(), name="Huy hiệu vector")


@pytest.fixture(scope="module")
def vector_holes():
    return vectorize_image(holes(), name="Chữ O vector")


def test_auto_keeps_real_flat_logo_colors(vector_badge):
    assert vector_badge.color_count == 4
    assert {layer.color for layer in vector_badge.artwork.layers} == {"#1d3740", "#d3ab60", "#fff8e7", "#35755b"}
    assert 10 <= vector_badge.region_count < 100
    assert vector_badge.settings.max_colors == 8


def test_holes_alpha_and_opaque_white_are_different(vector_holes):
    art = vector_holes.artwork
    assert vector_holes.color_count == 2
    assert vector_holes.region_count == 3
    white = next(layer.id for layer in art.layers if layer.color == "#ffffff")
    transparent_center, white_center = Point(115, 130), Point(415, 130)
    assert not any(region.geometry_px.covers(transparent_center) for region in art.regions)
    assert any(region.layer_id == white and region.geometry_px.covers(white_center) for region in art.regions)
    assert coverage_is_valid([region.geometry_px for region in art.regions])


def test_shared_edges_have_no_gaps_or_overlaps():
    image = Image.new("RGBA", (130, 100), "#ffffff")
    draw = ImageDraw.Draw(image)
    draw.polygon([(0, 0), (95, 0), (80, 40), (130, 70), (0, 100)], fill="#1d3740")
    draw.rectangle((40, 15, 70, 85), fill="#d3ab60")
    result = vectorize_image(image, VectorSettings(detail="detailed"))
    shapes = [region.geometry_px for region in result.artwork.regions]
    assert coverage_is_valid(shapes)
    assert abs(sum(shape.area for shape in shapes)-13000) < 0.001
    for index, shape in enumerate(shapes):
        for other in shapes[index+1:]:
            assert shape.intersection(other).area < 1e-6


def gradient_noise():
    rng = np.random.default_rng(123)
    height, width = 160, 240
    x, y = np.meshgrid(np.linspace(0, 1, width), np.linspace(0, 1, height))
    image = np.stack([40+170*x, 50+130*y, 190-130*x+30*y], axis=-1)
    image = np.uint8(np.clip(image+rng.normal(0, 9, image.shape), 0, 255))
    return Image.fromarray(image)


def test_balancing_limits_palette_and_reduces_noise():
    image = gradient_noise()
    detailed = vectorize_image(image, VectorSettings(automatic_colors=False, max_colors=12, detail="detailed"))
    balanced = vectorize_image(image, VectorSettings())
    simple = vectorize_image(image, VectorSettings(detail="simple"))
    assert 4 <= balanced.color_count <= 8
    assert balanced.region_count < detailed.region_count
    assert simple.region_count <= balanced.region_count
    assert balanced.region_count <= 500
    assert coverage_is_valid([region.geometry_px for region in balanced.artwork.regions])


def test_svg_pdf_are_true_vectors_with_mm_and_orientation(tmp_path, vector_holes, qapp):
    files = export_vector_bundle(vector_holes, tmp_path)
    root = ET.fromstring(files[0].read_bytes())
    assert root.attrib["width"] == "80mm"
    assert root.attrib["fill-rule"] == "evenodd"
    assert not root.findall(".//{http://www.w3.org/2000/svg}image")
    paths = root.findall(".//{http://www.w3.org/2000/svg}path")
    assert len(paths) == vector_holes.region_count
    reader = PdfReader(files[1])
    page = reader.pages[0]
    assert len(reader.pages) == 1
    assert len(page.images) == 0
    assert abs(float(page.mediabox.width)*25.4/72-80) < 0.001
    assert abs(float(page.mediabox.height)*25.4/72-vector_holes.artwork.height_mm(80)) < 0.001
    assert b"f*" in page.get_contents().get_data()  # Even-odd fill preserves holes.
    preview = Image.open(files[2]).convert("RGBA")
    assert preview.getpixel((round(115/531*preview.width), preview.height//2))[3] == 0
    assert preview.getpixel((round(415/531*preview.width), preview.height//2))[3] == 255


def test_vector_geometry_and_settings_survive_project_save(tmp_path, vector_badge):
    art = vector_badge.artwork
    file = tmp_path/"Vector đã chọn.muitheu"
    settings = Settings(colors=4)
    save_project(file, art, settings, art.layers)
    loaded, restored = load_project(file)
    assert loaded.vector_info == art.vector_info
    assert [(r.id, r.geometry_px.wkb) for r in loaded.regions] == [(r.id, r.geometry_px.wkb) for r in art.regions]
    plan = generate_plan(loaded, restored)
    assert plan.stitch_count > 1000 and plan.color_changes == 3


def test_jpeg_exif_and_file_unicode(tmp_path):
    image = Image.new("RGB", (60, 30), "#285b4b")
    exif = Image.Exif()
    exif[274] = 6
    source = tmp_path/"Ảnh có hướng.jpg"
    image.save(source, exif=exif)
    result = vectorize_image(source)
    assert result.artwork.image.size == (30, 60)
    assert result.artwork.source_name == source.stem


def test_invalid_input_cancel_and_overwrite(tmp_path, vector_holes, qapp):
    for settings in (VectorSettings(max_colors=1), VectorSettings(detail="bad"), VectorSettings(width_mm=float("nan"))):
        with pytest.raises(DigitizeError):
            vectorize_image(holes(), settings)
    with pytest.raises(DigitizeError):
        vectorize_image(Image.new("RGBA", (20, 20)))
    cancel = Event()
    cancel.set()
    with pytest.raises(Cancelled):
        vectorize_image(holes(), cancel=cancel)
    files = export_vector_bundle(vector_holes, tmp_path)
    before = {path.name: path.read_bytes() for path in files}
    with pytest.raises(FileExistsError):
        export_vector_bundle(vector_holes, tmp_path)
    with pytest.raises(Cancelled):
        export_vector_bundle(vector_holes, tmp_path, overwrite=True, cancel=cancel)
    assert {path.name: path.read_bytes() for path in files} == before
