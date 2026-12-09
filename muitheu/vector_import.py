"""Import solid vector regions without raster tracing or palette quantization."""
from __future__ import annotations

from io import StringIO
from math import hypot, isfinite
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import fromstring
from PIL import Image, ImageDraw
from shapely import affinity, make_valid
from shapely.geometry import GeometryCollection, LineString, Polygon, box
from shapely.ops import polygonize, unary_union
from svgelements import Arc, Close, Color, CubicBezier, Group, Matrix, Move, Path as SvgPath, Shape, SVG

from .models import Artwork, Cancelled, DigitizeError, Layer, Region

MAX_FILE = 40_000_000
MAX_POINTS = 300_000
MAX_OBJECTS = 5000
MM_PER_PX = 25.4/96


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def _xy(point):
    return float(point.x), float(point.y)


def _flat_segment(segment, tolerance, output, depth=0, t0=0., t1=1.):
    a, b = _xy(segment.point(t0)), _xy(segment.point(t1))
    def distance(point):
        if a == b: return hypot(point[0]-a[0], point[1]-a[1])
        return abs((b[0]-a[0])*(a[1]-point[1])-(a[0]-point[0])*(b[1]-a[1]))/hypot(b[0]-a[0], b[1]-a[1])
    error = max(distance(_xy(segment.point(t0+(t1-t0)*fraction))) for fraction in (.25, .5, .75))
    if error <= tolerance or depth >= 14:
        output.append(b)
    else:
        mid = (t0+t1)/2
        _flat_segment(segment, tolerance, output, depth+1, t0, mid)
        _flat_segment(segment, tolerance, output, depth+1, mid, t1)
    if len(output) > MAX_POINTS:
        raise DigitizeError("Đường vector có quá nhiều điểm. Hãy làm gọn đường cong trước.")


def path_rings(path, tolerance=.08):
    rings, current = [], []
    for segment in path:
        if isinstance(segment, Move):
            if len(current) > 1: rings.append(current)
            current = [_xy(segment.end)]
        else:
            if not current and segment.start is not None: current.append(_xy(segment.start))
            if isinstance(segment, Close):
                if current and current[-1] != current[0]: current.append(current[0])
            else:
                _flat_segment(segment, tolerance, current)
    if len(current) > 1: rings.append(current)
    return rings


def filled_geometry(rings, rule="nonzero"):
    """Resolve nested paths and self intersections with SVG/PDF winding rules."""
    closed = [points+[points[0]] if points[-1] != points[0] else points
              for points in rings if len(points) >= 3]
    if not closed: return GeometryCollection()
    lines = unary_union([LineString(points) for points in closed])
    pieces = []
    for face in polygonize(lines):
        point = face.representative_point(); winding = 0
        for ring in closed:
            for (ax, ay), (bx, by) in zip(ring, ring[1:]):
                cross = (bx-ax)*(point.y-ay)-(point.x-ax)*(by-ay)
                if ay <= point.y < by and cross > 0: winding += 1
                elif by <= point.y < ay and cross < 0: winding -= 1
        if (winding % 2 != 0) if rule == "evenodd" else winding != 0:
            pieces.append(face)
    return unary_union(pieces) if pieces else GeometryCollection()


def _transform(shape, matrix):
    return affinity.affine_transform(shape, [matrix.a, matrix.c, matrix.b, matrix.d, matrix.e, matrix.f])


def _css(node):
    return {key.strip(): value.strip() for item in node.get("style", "").split(";") if ":" in item
            for key, value in [item.split(":", 1)]}


def _solid(color, opacity=1):
    if color is None or color.value is None: return None
    alpha = color.alpha/255*float(opacity)
    if alpha <= .001: return None
    if alpha < .999:
        raise DigitizeError("Vector có màu bán trong suốt. Hãy chuyển thành các mảng màu đục trước khi nhập.")
    return f"#{color.red:02x}{color.green:02x}{color.blue:02x}"


def _shape_parts(element):
    values = element.values
    for key in ("mask", "filter"):
        if values.get(key) not in (None, "none", ""):
            raise DigitizeError("SVG có mask hoặc hiệu ứng lọc. Hãy chuyển hiệu ứng thành mảng vector kín trước.")
    for key in ("fill", "stroke"):
        if "url(" in str(values.get(key, "")):
            raise DigitizeError("SVG có chuyển sắc hoặc pattern. Hãy chuyển thành mảng màu phẳng trước.")
    path = SvgPath(element)
    matrix = Matrix(path.transform)
    path.transform = Matrix()
    scale = max(hypot(matrix.a, matrix.b), hypot(matrix.c, matrix.d), .0001)
    rings = path_rings(path, .08/scale)
    parts = []
    color = _solid(element.fill, values.get("fill-opacity", 1))
    if color:
        shape = filled_geometry(rings, values.get("fill-rule", "nonzero"))
        if not shape.is_empty: parts.append((_transform(shape, matrix), color))
    color = _solid(element.stroke, values.get("stroke-opacity", 1))
    if color and element.stroke_width > 0:
        caps = {"round": 1, "butt": 2, "square": 3}.get(values.get("stroke-linecap", "butt"), 2)
        joins = {"round": 1, "miter": 2, "bevel": 3}.get(values.get("stroke-linejoin", "miter"), 2)
        if values.get("stroke-dasharray") not in (None, "none", ""):
            raise DigitizeError("SVG có nét đứt. Hãy chuyển nét đứt thành các mảng riêng trước.")
        shape = unary_union([LineString(points).buffer(float(element.stroke_width)/2, cap_style=caps, join_style=joins)
                             for points in rings if len(points) > 1])
        if not shape.is_empty: parts.append((_transform(shape, matrix), color))
    return parts


def read_svg(path, cancel=None):
    try:
        root = fromstring(path.read_bytes())
    except Exception as exc:
        raise DigitizeError("Không đọc được SVG an toàn: "+str(exc)[:180]) from exc
    all_nodes = list(root.iter())
    if len(all_nodes) > 25000: raise DigitizeError("SVG có quá nhiều đối tượng.")
    ids = set()
    for index, node in enumerate(all_nodes):
        tag = node.tag.rsplit("}", 1)[-1]
        # svgelements uses a rounded inch/mm coefficient. Normalize physical
        # length attributes ourselves so a 100 mm design fits a 100 mm hoop.
        for attribute in ("width", "height", "x", "y", "cx", "cy", "r", "rx", "ry", "stroke-width"):
            value = node.get(attribute, "")
            length = re.fullmatch(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(mm|cm|in|pt|pc|Q)\s*", value)
            if length:
                factor = {"mm": 96/25.4, "cm": 96/2.54, "in": 96, "pt": 96/72, "pc": 16, "Q": 96/101.6}[length[2]]
                node.set(attribute, f"{float(length[1])*factor:.12f}")
        if tag in ("script", "foreignObject", "image"):
            raise DigitizeError("SVG chứa ảnh nhúng, script hoặc nội dung HTML. Hãy xuất SVG thuần vector.")
        for key, value in node.attrib.items():
            if key.rsplit("}", 1)[-1] == "href" and not value.startswith("#"):
                raise DigitizeError("SVG có tài nguyên bên ngoài. Hãy nhúng thành đường vector trước.")
        if tag == "style" and ("@import" in (node.text or "") or re.search(r"url\(\s*['\"]?(?:https?:|file:)", node.text or "")):
            raise DigitizeError("SVG có stylesheet bên ngoài.")
        identifier = node.get("id")
        if identifier and identifier in ids: raise DigitizeError("SVG có ID đối tượng trùng nhau.")
        if not identifier: identifier = f"__muitheu_import_{index}__"; node.set("id", identifier)
        ids.add(identifier)
    parents = {child: node for node in all_nodes for child in node}
    by_id = {node.get("id"): node for node in all_nodes}
    # Reject recursive <use> before the SVG parser expands instances.
    visits = 0
    def check_use(node, chain=()):
        nonlocal visits
        visits += 1
        if visits > 50000: raise DigitizeError("SVG có quá nhiều tham chiếu lặp. Hãy mở rộng các bản sao thành path trước.")
        if visits % 500 == 0: _check(cancel)
        if len(chain) > 24: raise DigitizeError("SVG có tham chiếu lồng quá sâu.")
        if node.tag.rsplit("}", 1)[-1] == "use":
            target = next((v[1:] for k, v in node.attrib.items() if k.rsplit("}", 1)[-1] == "href"), None)
            if target in chain: raise DigitizeError("SVG có tham chiếu vòng.")
            if target in by_id: check_use(by_id[target], chain+(target,))
        for child in node: check_use(child, chain)
    check_use(root)
    _check(cancel)
    try:
        document = SVG.parse(StringIO(ET.tostring(root, encoding="unicode")), reify=False, ppi=96,
                             parse_display_none=False)
    except Exception as exc:
        raise DigitizeError("Không phân tích được đường SVG: "+str(exc)[:180]) from exc
    elements = list(document.elements())
    parsed = {getattr(element, "id", None): element for element in elements}
    clip_cache = {}
    def clip_geometry(identifier):
        if identifier in clip_cache: return clip_cache[identifier]
        node = by_id.get(identifier)
        if node is None: raise DigitizeError("SVG thiếu đường clipping được tham chiếu.")
        if node.get("clipPathUnits", "userSpaceOnUse") != "userSpaceOnUse":
            raise DigitizeError("SVG dùng clipping theo bounding box. Hãy áp dụng clipping thành đường kín trước.")
        wrapper = ET.Element("{http://www.w3.org/2000/svg}svg", {"width": "10000", "height": "10000"})
        group = ET.SubElement(wrapper, "{http://www.w3.org/2000/svg}g", {"transform": node.get("transform", "")})
        for child in node: group.append(child)
        clip_svg = SVG.parse(StringIO(ET.tostring(wrapper, encoding="unicode")), reify=False)
        shapes = []
        for element in clip_svg.elements():
            if not isinstance(element, Shape): continue
            if element.values.get("clip-path") not in (None,"none",""):
                raise DigitizeError("SVG có clipping lồng nhau. Hãy áp dụng clipping thành đường kín trước.")
            # Clip geometry has no painted stroke; its fill paint is irrelevant.
            element.fill = Color("black"); element.stroke = Color("none")
            element.values["fill-rule"] = element.values.get("clip-rule", "nonzero")
            shapes.extend(part for part, _ in _shape_parts(element))
        shape = unary_union(shapes)
        clip_cache[identifier] = shape
        return shape
    objects = []; point_count = 0
    for number, element in enumerate(elements):
        if number % 32 == 0: _check(cancel)
        if element.__class__.__name__ == "Text" and getattr(element, "text", "").strip():
            raise DigitizeError("SVG còn chữ dạng font. Hãy chuyển chữ thành đường (outline/path) trước.")
        if not isinstance(element, Shape): continue
        if element.values.get("visibility") in ("hidden", "collapse"): continue
        computed_opacity = float(element.values.get("opacity", 1))
        if computed_opacity <= .001: continue
        if computed_opacity < .999: raise DigitizeError("SVG có màu bán trong suốt. Hãy chuyển thành màu đục trước.")
        node = by_id.get(getattr(element, "id", None))
        ancestors = []
        current = node
        while current is not None:
            ancestors.append(current); current = parents.get(current)
        opacity = 1.
        for ancestor in ancestors:
            opacity *= float(_css(ancestor).get("opacity", ancestor.get("opacity", "1")))
        if opacity <= .001: continue
        if opacity < .999: raise DigitizeError("SVG có nhóm bán trong suốt. Hãy chuyển thành màu đục trước.")
        clip = None
        for ancestor in ancestors:
            owner = parsed.get(ancestor.get("id"))
            value = getattr(owner, "values", {}).get("clip-path", _css(ancestor).get("clip-path", ancestor.get("clip-path", "")))
            if not value or value == "none": continue
            match = re.fullmatch(r"url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)", value)
            if not match: raise DigitizeError("SVG có clipping chưa hỗ trợ.")
            matrix = getattr(owner, "transform", Matrix())
            if ancestor is root: matrix = Matrix(element.values.get("viewport_transform", ""))
            shape = _transform(clip_geometry(match[1]), matrix)
            clip = shape if clip is None else clip.intersection(shape)
        angle = None
        if node is not None and node.get("{http://inkstitch.org/namespace}angle") is not None:
            angle = float(node.get("{http://inkstitch.org/namespace}angle"))
        for part, (shape, color) in enumerate(_shape_parts(element)):
            point_count += sum(len(p.exterior.coords)+sum(len(r.coords) for r in p.interiors) for p in _polygons(shape))
            if point_count > MAX_POINTS: raise DigitizeError("SVG có hơn 300.000 điểm hình học. Hãy làm gọn file nguồn.")
            if clip is not None: shape = shape.intersection(clip)
            if document.width and document.height:
                shape = shape.intersection(box(0, 0, float(document.width), float(document.height)))
            if shape.is_empty: continue
            shape = affinity.scale(shape, MM_PER_PX, MM_PER_PX, origin=(0, 0))
            objects.append((shape, color, f"{getattr(element, 'id', 'shape')}-{part}", angle))
        if len(objects) > MAX_OBJECTS: raise DigitizeError("SVG có hơn 5.000 vùng.")
    return objects, {"kind": "imported-svg", "source_objects": len(objects)}


def _polygons(shape):
    if shape.geom_type == "Polygon": yield shape
    elif hasattr(shape, "geoms"):
        for part in shape.geoms: yield from _polygons(part)


def assemble_vector(path, objects, info, cancel=None):
    covered = GeometryCollection(); visible = []
    for index, (shape, color, identifier, angle) in enumerate(reversed(objects)):
        if index % 32 == 0: _check(cancel)
        shape = make_valid(shape)
        shape = unary_union(list(_polygons(shape)))
        if shape.is_empty: continue
        exposed = shape.difference(covered)
        if not exposed.is_empty: visible.append((exposed, color, identifier, angle))
        covered = covered.union(shape)
    if not visible: raise DigitizeError("File không có mảng vector có thể thêu.")
    x0, y0, x1, y1 = covered.bounds
    width, height = x1-x0, y1-y0
    width, height = round(width, 4), round(height, 4)
    if not all(isfinite(v) for v in (width, height)) or min(width, height) < .01 or max(width, height) > 20000:
        raise DigitizeError("Kích thước hình vector không hợp lệ.")
    palette = list(dict.fromkeys(color for _, color, _, _ in reversed(visible)))
    if len(palette) > 16: raise DigitizeError(f"Vector có {len(palette)} màu. Bản này giữ tối đa 16 màu; hãy gộp màu trong file nguồn.")
    factor = min(1400/max(width, height), 20)
    pixel_width = max(1, round(width*factor)); factor = pixel_width/width
    pixel_height = max(1, round(height*factor))
    layers = [Layer(f"import-color-{i}", color, f"Chỉ {i+1:02d}") for i, color in enumerate(palette)]
    layer_map = {layer.color: layer.id for layer in layers}
    regions = []
    for shape, color, identifier, angle in reversed(visible):
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", identifier)[:65]
        for part in _polygons(shape):
            geometry = affinity.scale(affinity.translate(part, -x0, -y0), factor, factor, origin=(0, 0))
            region = Region(f"import-{len(regions)+1}-{safe_id}", layer_map[color], geometry, angle_deg=angle)
            region.validate(); regions.append(region)
    if len(regions) > MAX_OBJECTS: raise DigitizeError("Vector sau xử lý có hơn 5.000 vùng.")
    # This raster is only the source-view thumbnail. Stitch geometry remains vector.
    image = Image.new("RGBA", (pixel_width*2, pixel_height*2))
    for region in regions:
        mask = Image.new("L", image.size)
        draw = ImageDraw.Draw(mask)
        draw.polygon([(x*2, y*2) for x, y in region.geometry_px.exterior.coords], fill=255)
        for ring in region.geometry_px.interiors:
            draw.polygon([(x*2, y*2) for x, y in ring.coords], fill=0)
        color = next(layer.color for layer in layers if layer.id == region.layer_id)
        image.paste(Image.new("RGBA", image.size, color), (0, 0), mask)
    image = image.resize((pixel_width, pixel_height), Image.Resampling.LANCZOS)
    info.update(width_mm=width, height_mm=height, source_file=path.name, direct_geometry=True,
                colors_preserved=True, regions=len(regions))
    warning = "Đã nhập đường vector gốc, giữ màu và kích thước; không tách màu từ ảnh xem trước."
    warnings = [warning]
    if info.get("cmyk_converted"):
        warnings.append("PDF có CMYK: đã đổi sang RGB theo công thức số học, không dùng profile ICC. Đối chiếu màu cuộn chỉ thực tế.")
    return Artwork(path, path.stem, image, image.size, (0, 0, *image.size), layers, regions, warnings, info, routing_version=2)


def load_vector(source, *, page=0, cancel=None):
    path = Path(source)
    if not path.is_file() or path.stat().st_size > MAX_FILE:
        raise DigitizeError("File vector không tồn tại hoặc lớn hơn 40 MB.")
    _check(cancel)
    try:
        if path.suffix.lower() == ".svg": objects, info = read_svg(path, cancel)
        elif path.suffix.lower() == ".pdf":
            from .pdf_import import read_pdf
            objects, info = read_pdf(path, page, cancel)
        else: raise DigitizeError("Hãy chọn SVG hoặc PDF vector.")
        return assemble_vector(path, objects, info, cancel)
    except (DigitizeError, Cancelled): raise
    except Exception as exc:
        raise DigitizeError("Không nhập được vector: "+str(exc)[:240]) from exc
