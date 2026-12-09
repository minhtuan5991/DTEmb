from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from shapely import affinity, coverage_is_valid
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from muitheu.artwork import load_artwork
from muitheu.coverage import coverage_polygons
from muitheu.engines import generate_plan
from muitheu.models import Artwork, Command, Layer, Region, Settings, StitchPlan
from muitheu.preview import StitchRenderer, render_preview
from muitheu.segmentation import lab_colors, segment_colors


def detail_artwork(noisy=False):
    """An original, eight-colour test target with nested facial-like details."""
    image = Image.new("RGBA", (260, 280))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((10, 10, 249, 269), 20, fill="#f5b448")
    draw.rectangle((15, 15, 244, 53), fill="#bb122b")
    draw.rectangle((15, 54, 244, 77), fill="#fff1d7")
    draw.ellipse((60, 82, 200, 226), fill="#7d4428")
    draw.ellipse((82, 103, 178, 204), fill="#181513")
    draw.ellipse((105, 163, 159, 196), fill="#ef6b8b")
    draw.polygon(((92, 107), (108, 110), (100, 133)), fill="#fff1d7")
    draw.ellipse((105, 82, 155, 103), fill="#513a30")
    draw.rectangle((32, 98, 48, 116), fill="#b96a31")
    draw.rectangle((211, 98, 227, 116), fill="#b96a31")
    draw.rectangle((32, 229, 227, 257), fill="#181513")
    draw.rectangle((40, 237, 46, 249), fill="#fff1d7")
    # A transparent hole and detached opaque white island must remain distinct.
    draw.ellipse((210, 175, 231, 196), fill=(0, 0, 0, 0))
    draw.rectangle((0, 0, 2, 2), fill="#fff1d7")
    if noisy:
        values = np.array(image)
        rng = np.random.default_rng(20261207)
        values[:, :, :3] = np.clip(values[:, :, :3].astype(float)+rng.normal(0, 7, values[:, :, :3].shape), 0, 255)
        image = Image.fromarray(values)
    return image


@pytest.mark.parametrize("colors", (4, 5, 8, 12, 16))
def test_dark_mouth_is_retained_when_color_count_increases(colors):
    art = load_artwork(detail_artwork(noisy=True), colors)
    mouth = Point(130, 143)
    owners = [r for r in art.regions if r.geometry_px.covers(mouth)]
    assert len(owners) == 1
    layer = next(layer for layer in art.layers if layer.id == owners[0].layer_id)
    assert lab_colors([Image.new("RGB", (1, 1), layer.color).getpixel((0, 0))])[0, 0] < 25
    assert art.layers[-1].id == layer.id  # Dark detail is sewn after broad fills.
    assert len(art.layers) <= colors
    assert len(art.regions) < 100
    shapes = [region.geometry_px for region in art.regions]
    assert coverage_is_valid(shapes)
    assert sum(shape.area for shape in shapes)-unary_union(shapes).area < 1e-6
    assert not any(shape.covers(Point(220, 185)) for shape in shapes)
    assert any(shape.covers(Point(1, 1)) for shape in shapes)


def test_true_flat_palette_keeps_teeth_tongue_and_black_exactly():
    image = detail_artwork()
    art = load_artwork(image, 8)
    expected = {tuple(rgb) for rgb in np.asarray(image)[:, :, :3][np.asarray(image)[:, :, 3] >= 128]}
    actual = {Image.new("RGB", (1, 1), layer.color).getpixel((0, 0)) for layer in art.layers}
    assert actual == expected
    shapes = [r.geometry_px for r in art.regions]
    assert abs(unary_union(shapes).area-int((np.asarray(image)[:, :, 3] >= 128).sum())) < 1e-6


def test_small_pink_accent_kept_with_eight_colors_even_in_texture():
    art = load_artwork(detail_artwork(noisy=True), 8)
    owner = next(r for r in art.regions if r.geometry_px.covers(Point(130, 180)))
    layer = next(layer for layer in art.layers if layer.id == owner.layer_id)
    red, green, blue = Image.new("RGB", (1, 1), layer.color).getpixel((0, 0))
    assert red > green*1.2 and blue > green*1.15


def test_shared_edges_retain_diagonal_contacts_and_nested_holes():
    labels = np.array([[0, -1, 1, 1, 1], [-1, 0, 1, 0, 1], [1, 1, 1, 1, 1],
                       [1, 0, 1, 0, 1], [1, 1, 1, 1, 1]], dtype=np.int16)
    polygons, indices = coverage_polygons(labels)
    assert coverage_is_valid(polygons)
    assert sum(p.area for p in polygons) == int((labels >= 0).sum())
    for y, row in enumerate(labels):
        for x, expected in enumerate(row):
            owners = [label for polygon, label in zip(polygons, indices) if polygon.covers(Point(x+.5, y+.5))]
            assert owners == ([] if expected < 0 else [expected])


def test_segmentation_is_deterministic_and_transparent_rgb_does_not_consume_colors():
    image = np.array(detail_artwork(noisy=True))
    first = segment_colors(image, 8)
    image[image[:, :, 3] == 0, :3] = (0, 255, 234)
    second = segment_colors(image, 8)
    assert np.array_equal(first[0], second[0])
    assert np.array_equal(first[1], second[1])


def thread_plan():
    art = Artwork(None, "Kiểm tra sợi", Image.new("RGBA", (100, 100)), (100, 100), (0, 0, 100, 100),
                  [Layer("dark", "#242020", "Tối")], [Region("area", "dark", box(0, 0, 100, 100))])
    commands = [Command(-15, -8, "jump", "dark", "area"), Command(15, -8, "stitch", "dark", "area"),
                Command(15, 8, "jump", "dark", "area"), Command(-15, 8, "stitch", "dark", "area"),
                Command(-15, 8, "end", "dark", "area")]
    return StitchPlan(art, Settings(width_mm=40), commands, art.layers, [])


def test_raised_thread_and_cad_only_render_actual_stitches():
    plan = thread_plan()
    before = list(plan.commands)
    thread = render_preview(plan, pixels_per_mm=20)
    cad = render_preview(plan, pixels_per_mm=20, style="cad")
    assert plan.commands == before
    # No flat geometry is painted to conceal a jump or an unsewn interior.
    assert thread.getpixel((400, 400))[3] == 0
    assert cad.getpixel((400, 400))[3] == 0
    assert thread.getpixel((700, 400))[3] == 0
    assert np.count_nonzero(np.asarray(thread)[:, :, 3]) > np.count_nonzero(np.asarray(cad)[:, :, 3])
    prefix = StitchRenderer(plan, 20)
    for command in plan.commands[:2]:
        prefix.command(command)
    assert prefix.snapshot().getpixel((400, 560))[3] == 0
    for command in plan.commands[2:]:
        prefix.command(command)
    assert prefix.snapshot().tobytes() == thread.tobytes()


def test_dark_region_reaches_both_machine_engines():
    art = load_artwork(detail_artwork(noisy=True), 8)
    mouth = next(r for r in art.regions if r.geometry_px.covers(Point(130, 143)))
    for engine in ("native", "zigzag"):
        plan = generate_plan(art, Settings(colors=8, width_mm=60, engine=engine))
        assert sum(c.kind == "stitch" and c.region_id == mouth.id for c in plan.commands) > 150
        assert plan.color_changes <= 7


def test_boundary_rounding_does_not_create_a_jump_on_each_fill_row():
    art = Artwork(None, "Biên lệch lưới kim", Image.new("RGBA", (100, 100)), (100, 100), (0, 0, 100, 100),
                  [Layer("green", "#285b4b", "Xanh")],
                  [Region("rectangle", "green", box(12.4, 14.7, 87.7, 91.3))], routing_version=2)
    settings = Settings(colors=1, angle_deg=27)
    before = generate_plan(replace(art, routing_version=1), settings)
    after = generate_plan(art, settings)
    assert before.jump_count > 30
    assert after.jump_count == 1
    assert len(after.commands) < len(before.commands)


@pytest.mark.parametrize("locks", (False, True))
def test_optimized_connectors_and_ties_stay_in_rounded_region_envelope(locks):
    from muitheu.samples import holes
    art = load_artwork(holes(), 2)
    settings = Settings(colors=2, angle_deg=41, underlay=True, lock_stitches=locks)
    plan = generate_plan(art, settings)
    scale = settings.width_mm/art.image.width
    shapes = {r.id: affinity.translate(affinity.scale(r.geometry_px, scale, scale, origin=(0, 0)),
                                       -settings.width_mm/2, -art.height_mm(settings.width_mm)/2).buffer(.09)
              for r in art.regions}
    previous = (0, 0)
    for command in plan.commands:
        point = (command.x, command.y)
        if command.kind == "stitch" and previous != point:
            assert LineString([previous, point]).difference(shapes[command.region_id]).length < .01
        previous = point
