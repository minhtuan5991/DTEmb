"""Read solid PDF drawing operators as geometry; embedded bitmaps are not traced."""
from __future__ import annotations

from copy import deepcopy
from math import hypot, isfinite

from pypdf import PdfReader
from pypdf.generic import ContentStream
from shapely import affinity
from shapely.geometry import LineString, box
from shapely.ops import unary_union
from svgelements import CubicBezier, Point

from .models import DigitizeError
from .vector_import import _check, _flat_segment, filled_geometry, MAX_OBJECTS, MAX_POINTS


def page_count(path):
    try:
        reader = PdfReader(path)
        if reader.is_encrypted: raise DigitizeError("PDF được bảo vệ. Hãy xuất bản PDF không mật khẩu.")
        return len(reader.pages)
    except DigitizeError: raise
    except Exception as exc: raise DigitizeError("Không đọc được PDF: "+str(exc)[:160]) from exc


def _object(value):
    return value.get_object() if hasattr(value, "get_object") else value


def _concat(m, n):
    a, b, c, d, e, f = m
    g, h, i, j, k, l = n
    return (a*g+c*h, b*g+d*h, a*i+c*j, b*i+d*j, a*k+c*l+e, b*k+d*l+f)


def _point(matrix, x, y):
    a, b, c, d, e, f = matrix
    return a*float(x)+c*float(y)+e, b*float(x)+d*float(y)+f


def _color(values, space):
    numbers = [float(value) for value in values]
    if not all(isfinite(v) for v in numbers): raise DigitizeError("PDF có giá trị màu không hợp lệ.")
    if space in ("/DeviceRGB", "/RGB") and len(numbers) == 3: rgb = numbers
    elif space in ("/DeviceGray", "/G") and len(numbers) == 1: rgb = numbers*3
    elif space in ("/DeviceCMYK", "/CMYK") and len(numbers) == 4:
        c, m, y, k = numbers
        rgb = [1-min(1, c+k), 1-min(1, m+k), 1-min(1, y+k)]
    else: raise DigitizeError("PDF dùng màu đặc biệt hoặc profile chưa hỗ trợ. Hãy xuất SVG hoặc PDF RGB màu phẳng.")
    return "#"+"".join(f"{round(max(0, min(1, value))*255):02x}" for value in rgb)


def read_pdf(path, page_index=0, cancel=None):
    reader = PdfReader(path)
    if reader.is_encrypted: raise DigitizeError("PDF được bảo vệ. Hãy xuất bản không mật khẩu.")
    if type(page_index) is not int or not 0 <= page_index < len(reader.pages):
        raise DigitizeError(f"Chọn trang PDF từ 1 đến {len(reader.pages)}.")
    page = reader.pages[page_index]
    if page.rotation: page.transfer_rotation_to_content()
    rectangle = page.cropbox
    user_unit = float(page.get("/UserUnit", 1))
    if not isfinite(user_unit) or user_unit <= 0 or user_unit > 1000: raise DigitizeError("PDF có đơn vị trang không hợp lệ.")
    objects = []
    budget = {"operations": 0, "points": 0, "cmyk": False}
    initial = {"matrix": (1., 0., 0., 1., 0., 0.), "fill": "#000000", "stroke": "#000000",
               "fill_space": "/DeviceGray", "stroke_space": "/DeviceGray", "width": 1., "cap": 0, "join": 0,
               "fill_alpha": 1., "stroke_alpha": 1., "text_mode": 0,
               "clip": box(float(rectangle.left), float(rectangle.bottom), float(rectangle.right), float(rectangle.top))}
    def process(stream, resources, initial_state, chain=()):
        if len(chain) > 12: raise DigitizeError("PDF có nhóm vector lồng quá sâu.")
        resources = _object(resources)
        state = dict(initial_state); stack = []; rings = []; current = []; pending_clip = None
        data = stream if isinstance(stream, ContentStream) else ContentStream(stream, reader)
        def flush():
            nonlocal current
            if len(current) > 1: rings.append(current)
            current = []
        def paint(shape, color, alpha):
            if alpha <= .001 or shape.is_empty: return
            if alpha < .999: raise DigitizeError("PDF có mảng bán trong suốt. Hãy chuyển thành màu đục trước.")
            if state.get("softmask"): raise DigitizeError("PDF dùng soft mask. Hãy áp dụng mask thành đường vector kín trước.")
            if state.get("blend") not in (None, "/Normal", "/Compatible"):
                raise DigitizeError("PDF dùng chế độ hòa trộn màu. Hãy chuyển thành các mảng màu phẳng trước.")
            shape = shape.intersection(state["clip"])
            if not shape.is_empty:
                objects.append((shape, color, f"pdf-object-{len(objects)+1}", None))
                if len(objects) > MAX_OBJECTS: raise DigitizeError("PDF có hơn 5.000 đối tượng vector.")
        for operands, op in data.operations:
            budget["operations"] += 1
            if budget["operations"] % 100 == 0: _check(cancel)
            if budget["operations"] > 300000: raise DigitizeError("PDF quá phức tạp. Hãy làm gọn file nguồn.")
            if op == b"q":
                if len(stack) > 64: raise DigitizeError("PDF có quá nhiều lớp trạng thái.")
                stack.append(dict(state))
            elif op == b"Q":
                if not stack: raise DigitizeError("PDF có trạng thái đồ họa không cân bằng.")
                state = stack.pop()
            elif op == b"cm":
                numbers = tuple(float(v) for v in operands)
                if len(numbers) != 6 or not all(isfinite(v) for v in numbers): raise DigitizeError("Ma trận PDF không hợp lệ.")
                state["matrix"] = _concat(state["matrix"], numbers)
            elif op == b"m":
                flush(); current = [_point(state["matrix"], *operands)]
            elif op == b"l": current.append(_point(state["matrix"], *operands))
            elif op in (b"c", b"v", b"y"):
                if not current: raise DigitizeError("Đường cong PDF thiếu điểm bắt đầu.")
                points = [_point(state["matrix"], *operands[i:i+2]) for i in range(0, len(operands), 2)]
                if op == b"v": points.insert(0, current[-1])
                elif op == b"y": points.insert(1, points[-1])
                curve = CubicBezier(Point(*current[-1]), *(Point(*p) for p in points))
                before = len(current); _flat_segment(curve, .06, current); budget["points"] += len(current)-before
            elif op == b"h":
                if current and current[-1] != current[0]: current.append(current[0])
            elif op == b"re":
                flush(); x, y, w, h = map(float, operands)
                current = [_point(state["matrix"], px, py) for px, py in ((x,y),(x+w,y),(x+w,y+h),(x,y+h),(x,y))]
            elif op in (b"W", b"W*"): pending_clip = "evenodd" if op == b"W*" else "nonzero"
            elif op in (b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"s", b"S", b"n"):
                if op in (b"s", b"b", b"b*") and current and current[-1] != current[0]: current.append(current[0])
                flush()
                if op in (b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
                    paint(filled_geometry(rings, "evenodd" if op.endswith(b"*") else "nonzero"), state["fill"], state["fill_alpha"])
                if op in (b"B", b"B*", b"b", b"b*", b"s", b"S"):
                    a, b, c, d, _, _ = state["matrix"]
                    sx, sy = hypot(a, b), hypot(c, d)
                    if abs(sx-sy) > 1e-5 or abs(a*c+b*d) > 1e-5:
                        raise DigitizeError("PDF có nét viền bị biến dạng không đều. Hãy chuyển stroke thành outline trước.")
                    if state.get("dashed"): raise DigitizeError("PDF có nét đứt. Hãy chuyển thành các mảng riêng.")
                    radius = state["width"]*sx/2
                    if radius > 0:
                        shape = unary_union([LineString(points).buffer(radius, cap_style={0:2,1:1,2:3}[state["cap"]],
                                                                      join_style={0:2,1:1,2:3}[state["join"]])
                                             for points in rings if len(points)>1])
                        paint(shape, state["stroke"], state["stroke_alpha"])
                if pending_clip:
                    state["clip"] = state["clip"].intersection(filled_geometry(rings, pending_clip))
                rings = []; pending_clip = None
            elif op in (b"rg", b"g", b"k", b"RG", b"G", b"K"):
                key = "fill" if op.islower() else "stroke"
                space = {b"rg":"/DeviceRGB",b"g":"/DeviceGray",b"k":"/DeviceCMYK",b"RG":"/DeviceRGB",b"G":"/DeviceGray",b"K":"/DeviceCMYK"}[op]
                budget["cmyk"] |= space == "/DeviceCMYK"
                state[key] = _color(operands, space); state[key+"_space"] = space
            elif op in (b"cs", b"CS"):
                key = "fill" if op == b"cs" else "stroke"
                space = str(operands[0])
                if space not in ("/DeviceRGB","/DeviceGray","/DeviceCMYK"):
                    raise DigitizeError("PDF dùng profile hoặc màu đặc biệt. Hãy xuất PDF RGB hoặc SVG màu phẳng.")
                state[key+"_space"] = space
            elif op in (b"sc", b"scn", b"SC", b"SCN"):
                key = "fill" if op.islower() else "stroke"
                budget["cmyk"] |= state[key+"_space"] == "/DeviceCMYK"
                state[key] = _color(operands, state[key+"_space"])
            elif op == b"w": state["width"] = max(0, float(operands[0]))
            elif op == b"J": state["cap"] = int(operands[0])
            elif op == b"j": state["join"] = int(operands[0])
            elif op == b"d": state["dashed"] = bool(operands[0])
            elif op == b"gs":
                values = _object(_object(resources.get("/ExtGState", {})).get(operands[0], {}))
                state["fill_alpha"] = float(values.get("/ca", state["fill_alpha"]))
                state["stroke_alpha"] = float(values.get("/CA", state["stroke_alpha"]))
                if "/SMask" in values: state["softmask"] = values["/SMask"] != "/None"
                if "/BM" in values: state["blend"] = str(values["/BM"])
            elif op == b"Do":
                name = operands[0]
                obj = _object(_object(resources.get("/XObject", {})).get(name))
                if obj is None: raise DigitizeError("PDF thiếu đối tượng được tham chiếu.")
                if obj.get("/Subtype") == "/Image":
                    raise DigitizeError("PDF chứa ảnh bitmap. Hãy chọn PDF/SVG có các mảng vector thật.")
                if obj.get("/Subtype") != "/Form": raise DigitizeError("PDF có đối tượng đồ họa chưa hỗ trợ.")
                identifier = id(obj)
                if identifier in chain: raise DigitizeError("PDF có tham chiếu vòng.")
                form_state = dict(state)
                form_state["matrix"] = _concat(state["matrix"], tuple(map(float, obj.get("/Matrix", (1,0,0,1,0,0)))))
                if "/BBox" in obj:
                    x0, y0, x1, y1 = map(float, obj["/BBox"])
                    region = box(x0, y0, x1, y1)
                    m = form_state["matrix"]
                    form_state["clip"] = state["clip"].intersection(affinity.affine_transform(region,[m[0],m[2],m[1],m[3],m[4],m[5]]))
                process(obj, obj.get("/Resources", resources), form_state, chain+(identifier,))
            elif op == b"Tr": state["text_mode"] = int(operands[0])
            elif op in (b"Tj", b"TJ", b"'", b'"') and state["text_mode"] != 3:
                if any(str(v).strip() for v in operands):
                    raise DigitizeError("PDF còn chữ dạng font. Hãy chuyển chữ thành outline/path trước khi nhập.")
            elif op in (b"sh", b"INLINE IMAGE"):
                raise DigitizeError("PDF có chuyển sắc hoặc ảnh bitmap. Hãy xuất thành mảng vector màu phẳng.")
            budget["points"] += 1
            if budget["points"] > MAX_POINTS: raise DigitizeError("PDF có quá nhiều điểm đường cong.")
    if page.get_contents() is not None: process(page.get_contents(), page.get("/Resources", {}), initial)
    factor = 25.4/72*user_unit
    converted = [(affinity.affine_transform(shape, [factor,0,0,-factor,-float(rectangle.left)*factor,float(rectangle.top)*factor]),
                  color, identifier, angle) for shape,color,identifier,angle in objects]
    return converted, {"kind":"imported-pdf", "source_page":page_index+1, "page_count":len(reader.pages),
                       "source_objects":len(objects), "color_conversion":"Device RGB/Gray; CMYK to RGB arithmetic",
                       "cmyk_converted":budget["cmyk"]}
