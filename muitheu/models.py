from __future__ import annotations

from dataclasses import asdict, dataclass, field
from math import isfinite
from pathlib import Path
from typing import Callable

from PIL import Image
from shapely.geometry.base import BaseGeometry


class DigitizeError(ValueError):
    """An actionable input/geometry error, safe to display to the user."""


class Cancelled(Exception):
    pass


Progress = Callable[[int, str], None]


@dataclass
class Settings:
    width_mm: float = 80.0
    colors: int = 4
    row_spacing_mm: float = 0.4
    stitch_length_mm: float = 3.0
    angle_deg: float = 15.0
    min_area_mm2: float = 0.08
    hoop_width_mm: float = 100.0
    hoop_height_mm: float = 100.0
    underlay: bool = False
    lock_stitches: bool = False
    trim_jumps: bool = False
    engine: str = "native"
    stitch_mode: str = "tatami"
    pull_compensation_mm: float = 0.0
    satin_spacing_mm: float = 0.4
    satin_max_length_mm: float = 7.0
    connector_policy: str = "legacy"
    optimize_connections: bool = False
    seam_overlap_mm: float = 0.0

    def validate(self) -> None:
        ranges = {
            "width_mm": (5, 500, "Chiều rộng phải từ 5 đến 500 mm."),
            "row_spacing_mm": (0.2, 2, "Khoảng hàng phải từ 0,2 đến 2 mm."),
            "stitch_length_mm": (0.5, 8, "Chiều dài mũi phải từ 0,5 đến 8 mm."),
            "angle_deg": (-180, 180, "Góc thêu phải từ −180 đến 180 độ."),
            "min_area_mm2": (0, 20, "Ngưỡng lọc vùng phải từ 0 đến 20 mm²."),
            "hoop_width_mm": (10, 500, "Chiều rộng khung không hợp lệ."),
            "hoop_height_mm": (10, 500, "Chiều cao khung không hợp lệ."),
            "pull_compensation_mm": (0, 1, "Bù co rút phải từ 0 đến 1 mm mỗi bên."),
            "seam_overlap_mm": (0, 1, "Chồng mép phải từ 0 đến 1 mm."),
            "satin_spacing_mm": (0.2, 2, "Khoảng Satin phải từ 0,2 đến 2 mm."),
            "satin_max_length_mm": (1, 12, "Chiều dài Satin tối đa phải từ 1 đến 12 mm."),
        }
        for key, (low, high, message) in ranges.items():
            value = getattr(self, key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not low <= value <= high:
                raise DigitizeError(message)
        if type(self.colors) is not int or not 1 <= self.colors <= 16:
            raise DigitizeError("Số màu phải từ 1 đến 16.")
        if self.engine not in ("native", "zigzag", "inkstitch"):
            raise DigitizeError("Bộ tạo mũi không được hỗ trợ.")
        if self.stitch_mode not in ("auto", "tatami", "satin", "run"):
            raise DigitizeError("Loại mũi không hợp lệ.")
        if self.connector_policy not in ("legacy", "short"):
            raise DigitizeError("Cách nối các hàng thêu không hợp lệ.")
        for key in ("underlay", "lock_stitches", "trim_jumps", "optimize_connections"):
            if type(getattr(self, key)) is not bool:
                raise DigitizeError("Tùy chọn thêu không hợp lệ.")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Layer:
    id: str
    color: str
    name: str
    code: str = ""
    enabled: bool = True
    angle_deg: float | None = None


@dataclass
class Region:
    id: str
    layer_id: str
    geometry_px: BaseGeometry
    stitch_type: str = "inherit"
    angle_deg: float | None = None
    style: RegionStyle = field(default_factory=lambda: RegionStyle())
    entry_px: tuple[float, float] | None = None
    exit_px: tuple[float, float] | None = None
    satin_rails: list[list[tuple[float, float]]] | None = None
    satin_rungs: list[list[tuple[float, float]]] = field(default_factory=list)
    curves: list[list[list[float]]] | None = None
    run_paths: list[list[tuple[float,float]]] | None = None
    satin_paths: list[list[tuple[float,float]]] | None = None
    font_underlay: dict = field(default_factory=dict)

    def validate(self) -> None:
        if self.stitch_type not in ("inherit", "auto", "tatami", "satin", "run"):
            raise DigitizeError("Loại mũi riêng của vùng không hợp lệ.")
        if self.angle_deg is not None and (isinstance(self.angle_deg, bool)
                or not isinstance(self.angle_deg, (int, float)) or not isfinite(self.angle_deg)
                or not -180 <= self.angle_deg <= 180):
            raise DigitizeError("Góc riêng của vùng phải từ −180 đến 180 độ.")
        self.style.validate()
        for point in (self.entry_px, self.exit_px):
            if point is not None: validate_point(point)
        if self.satin_rails is not None:
            if len(self.satin_rails) != 2 or any(not 2 <= len(rail) <= 2000 for rail in self.satin_rails):
                raise DigitizeError("Cột Satin cần đúng hai biên, mỗi biên ít nhất hai điểm.")
            for rail in self.satin_rails:
                for point in rail: validate_point(point)
        if len(self.satin_rungs) > 500:
            raise DigitizeError("Cột Satin có quá nhiều đường định hướng.")
        for rung in self.satin_rungs:
            if len(rung) != 2: raise DigitizeError("Đường định hướng Satin cần hai điểm.")
            for point in rung: validate_point(point)
        if self.curves is not None:
            if sum(len(ring) for ring in self.curves) > 2000:
                raise DigitizeError("Biên chỉnh sửa có quá nhiều nút; hãy làm gọn biên.")
            for ring in self.curves:
                if len(ring) < 3: raise DigitizeError("Mỗi đường kín cần ít nhất ba nút.")
                for node in ring:
                    if len(node) != 6: raise DigitizeError("Nút Bézier không hợp lệ.")
                    for i in (0, 2, 4): validate_point(node[i:i+2])
        for paths in (self.run_paths,self.satin_paths):
            if paths is None:continue
            if sum(len(path) for path in paths)>100000:raise DigitizeError("Đường thêu có quá nhiều điểm.")
            for path in paths:
                if len(path)<2:raise DigitizeError("Đường chạy cần ít nhất hai điểm.")
                for point in path:validate_point(point)
        allowed=('center_walk_underlay','contour_underlay','zigzag_underlay')
        if not isinstance(self.font_underlay,dict) or any(k not in allowed or type(v) is not bool for k,v in self.font_underlay.items()):
            raise DigitizeError('Thông tin lót font không hợp lệ.')


def validate_point(point):
    if (not isinstance(point, (list, tuple)) or len(point) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) or abs(v)>14000 for v in point)):
        raise DigitizeError("Tọa độ điểm chỉnh sửa không hợp lệ.")


@dataclass(frozen=True)
class RegionStyle:
    min_area_mm2: float | None = None
    row_spacing_mm: float | None = None
    stitch_length_mm: float | None = None
    satin_spacing_mm: float | None = None
    satin_max_length_mm: float | None = None
    pull_compensation_mm: float | None = None
    compensation_left_mm: float | None = None
    compensation_right_mm: float | None = None
    overlap_mm: float = 0.0
    underlay_mode: str = "inherit"
    underlay_spacing_mm: float = 1.2
    underlay_inset_mm: float = .25
    underlay_angle_deg: float | None = None
    lock_stitches: bool | None = None
    trim_jumps: bool | None = None
    satin_shortening_mm: float = .25
    satin_shortening_percent: float = 15.0

    def validate(self):
        ranges = {"min_area_mm2":(0,20),"row_spacing_mm":(.2,2), "stitch_length_mm":(.5,8), "satin_spacing_mm":(.2,2),
                  "satin_max_length_mm":(1,12), "pull_compensation_mm":(0,1),
                  "compensation_left_mm":(0,1), "compensation_right_mm":(0,1), "overlap_mm":(0,1),
                  "underlay_spacing_mm":(.5,5), "underlay_inset_mm":(0,2),
                  "underlay_angle_deg":(-180,180), "satin_shortening_mm":(0,2), "satin_shortening_percent":(0,50)}
        for key,(low,high) in ranges.items():
            value = getattr(self,key)
            if value is None and key in ("overlap_mm","underlay_spacing_mm","underlay_inset_mm","satin_shortening_mm","satin_shortening_percent"):
                raise DigitizeError(f"Thông số riêng của vùng cần một giá trị: {key}.")
            if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float))
                    or not isfinite(value) or not low<=value<=high):
                raise DigitizeError(f"Thông số riêng của vùng không hợp lệ: {key} ({low:g}–{high:g}).")
        if self.underlay_mode not in ("inherit","none","edge","center","zigzag","tatami","double_tatami","edge_tatami","edge_zigzag","font"):
            raise DigitizeError("Kiểu lót riêng của vùng không được hỗ trợ.")
        for key in ("lock_stitches","trim_jumps"):
            if getattr(self,key) is not None and type(getattr(self,key)) is not bool:
                raise DigitizeError("Tùy chọn khóa/cắt chỉ của vùng không hợp lệ.")

    def overrides(self):
        return {key:getattr(self,key) for key in ("min_area_mm2","row_spacing_mm","stitch_length_mm","satin_spacing_mm",
                "satin_max_length_mm","pull_compensation_mm","lock_stitches","trim_jumps") if getattr(self,key) is not None}


@dataclass
class Artwork:
    source_path: Path | None
    source_name: str
    image: Image.Image
    original_size: tuple[int, int]
    crop_box: tuple[int, int, int, int]
    layers: list[Layer]
    regions: list[Region]
    warnings: list[str] = field(default_factory=list)
    vector_info: dict = field(default_factory=dict)
    routing_version: int = 1
    geometry_edited: bool = False
    design_info: dict = field(default_factory=dict)

    def height_mm(self, width_mm: float) -> float:
        if self.vector_info.get("direct_geometry"):
            source_width = self.vector_info.get("width_mm", 0)
            source_height = self.vector_info.get("height_mm", 0)
            if (not isinstance(source_width, (int, float)) or not isinstance(source_height, (int, float))
                    or not isfinite(source_width) or not isfinite(source_height) or min(source_width, source_height) <= 0):
                raise DigitizeError("Kích thước vector trong dự án không hợp lệ.")
            return width_mm*source_height/source_width
        return width_mm * self.image.height / self.image.width


@dataclass(frozen=True)
class Command:
    x: float
    y: float
    kind: str
    layer_id: str = ""
    region_id: str = ""
    phase: str = "fill"


@dataclass
class StitchPlan:
    artwork: Artwork
    settings: Settings
    commands: list[Command]
    layers: list[Layer]
    warnings: list[str]
    skipped_regions: int = 0
    engine_info: dict = field(default_factory=dict)
    preflight: list = field(default_factory=list)

    @property
    def stitch_count(self) -> int:
        return sum(c.kind == "stitch" for c in self.commands)

    @property
    def jump_count(self) -> int:
        return sum(c.kind == "jump" for c in self.commands)

    @property
    def color_changes(self) -> int:
        return sum(c.kind == "color" for c in self.commands)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        stitches = [c for c in self.commands if c.kind == "stitch"]
        if not stitches:
            return (0, 0, 0, 0)
        return (min(c.x for c in stitches), min(c.y for c in stitches),
                max(c.x for c in stitches), max(c.y for c in stitches))

    def layer_stitches(self, layer_id: str) -> int:
        return sum(c.kind == "stitch" and c.layer_id == layer_id for c in self.commands)

