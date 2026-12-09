from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    from . import APP_TITLE
    parser = argparse.ArgumentParser(description=APP_TITLE+" — ảnh → file thêu máy, ngoại tuyến")
    parser.add_argument("source", nargs="?", type=Path, help="PNG/JPG/WebP, SVG/PDF vector hoặc dự án .muitheu")
    parser.add_argument("--cli", action="store_true", help="Số hóa không mở giao diện")
    parser.add_argument("--vector", action="store_true", help="Xuất SVG/PDF mảng màu, độc lập với bước tạo mũi")
    parser.add_argument("--vector-colors", type=int, default=0, help="0: tự cân bằng tối đa 8 màu; 2–16: chọn giới hạn màu bằng tay")
    parser.add_argument("--detail", choices=("simple", "balanced", "detailed"), default="balanced", help="Độ chi tiết mảng vector")
    parser.add_argument("--width", type=float, default=None, help="Chiều rộng mm; mặc định giữ kích thước vector, ảnh raster dùng 80 mm")
    parser.add_argument("--pdf-page", type=int, default=1, help="Trang PDF vector cần nhập, tính từ 1")
    parser.add_argument("--colors", type=int, default=4)
    parser.add_argument("--spacing", type=float, default=None)
    parser.add_argument("--length", type=float, default=None)
    parser.add_argument("--angle", type=float, default=15)
    parser.add_argument("--hoop", type=float, default=100, help="Khung vuông mm")
    parser.add_argument("--output", type=Path, default=Path("output"))
    parser.add_argument("--format", nargs="+", choices=("dst", "pes", "exp", "jef", "vp3"), default=["dst", "pes"])
    parser.add_argument("--engine", choices=("native", "zigzag", "inkstitch"), default=None, help="Bộ tạo mũi; ảnh/vector mới dùng Ink/Stitch, dự án giữ lựa chọn đã lưu")
    parser.add_argument("--stitch-mode", choices=("tatami", "auto", "satin", "run"), default=None)
    parser.add_argument("--pull-comp", type=float, default=None, help="Bù co rút mm cho vùng lấp đầy")
    parser.add_argument("--satin-spacing", type=float, default=None, help="Khoảng mũi Satin mm")
    parser.add_argument("--satin-max-length", type=float, default=None, help="Chiều dài tối đa riêng cho mũi Satin mm")
    parser.add_argument("--fabric", choices=("cotton", "knit", "fleece"), default=None, help="Áp dụng gợi ý vải; mặc định chọn engine nâng cao")
    parser.add_argument("--connectors", choices=("legacy", "short"), default=None, help="Ưu tiên đường nối ngắn hoặc underpath ở Ink/Stitch")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--samples", type=Path, help="Tạo hai PNG mẫu vào thư mục")
    parser.add_argument("--smoke-test", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.samples:
        from .samples import write_samples
        print("\n".join(str(path) for path in write_samples(args.samples)))
        return 0
    if args.vector:
        from .vectorize import VectorSettings, vectorize_image
        from .vector_export import export_vector_bundle
        try:
            if args.source is None:
                parser.error("Chế độ --vector cần ảnh PNG, JPG hoặc WebP.")
            settings = VectorSettings(width_mm=args.width if args.width is not None else 80, automatic_colors=args.vector_colors == 0,
                                      max_colors=8 if args.vector_colors == 0 else args.vector_colors, detail=args.detail)
            result = vectorize_image(args.source, settings)
            files = export_vector_bundle(result, args.output, overwrite=args.overwrite)
            print(json.dumps({"colors": result.color_count, "regions": result.region_count,
                              "files": [str(path.resolve()) for path in files]}, ensure_ascii=False, indent=2))
            return 0
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if args.cli:
        from .artwork import load_artwork
        from .export import export_bundle
        from .models import Settings
        from .project import load_project
        from .engines import generate_plan
        from dataclasses import replace
        try:
            if args.source is None:
                parser.error("Chế độ --cli cần đường dẫn ảnh hoặc .muitheu.")
            if args.source.suffix.lower() == ".muitheu":
                art, settings = load_project(args.source)
            else:
                if args.pdf_page < 1:
                    raise ValueError("Trang PDF phải từ 1 trở lên.")
                art = load_artwork(args.source, args.colors, pdf_page=args.pdf_page-1)
                imported = art.vector_info.get("direct_geometry")
                width = args.width if args.width is not None else art.vector_info["width_mm"] if imported else 80
                settings = Settings(width_mm=width, colors=len(art.layers) if imported else args.colors,
                                    row_spacing_mm=0.4 if args.spacing is None else args.spacing,
                                    stitch_length_mm=3.0 if args.length is None else args.length, angle_deg=args.angle,
                                    hoop_width_mm=args.hoop, hoop_height_mm=args.hoop,
                                    engine=args.engine or "inkstitch", connector_policy=args.connectors or "short")
                settings.validate()
            if args.fabric:
                from .presets import apply_preset
                settings = apply_preset(replace(settings, engine=args.engine or settings.engine), args.fabric)
            overrides = {key: value for key, value in {
                "engine": args.engine, "stitch_mode": args.stitch_mode,
                "pull_compensation_mm": args.pull_comp, "satin_spacing_mm": args.satin_spacing,
                "satin_max_length_mm": args.satin_max_length,
                "row_spacing_mm": args.spacing, "stitch_length_mm": args.length,
                "connector_policy": args.connectors,
                "width_mm": args.width,
            }.items() if value is not None}
            settings = replace(settings, **overrides)
            plan = generate_plan(art, settings)
            files = export_bundle(plan, args.output, formats=tuple(args.format), overwrite=args.overwrite)
            print(json.dumps({"stitches": plan.stitch_count, "color_changes": plan.color_changes,
                              "bounds_mm": plan.bounds, "files": [str(path.resolve()) for path in files],
                              "warnings": plan.warnings, "engine": plan.engine_info}, ensure_ascii=False, indent=2))
            return 0
        except Exception as exc:
            print(str(exc), file=sys.stderr)
            return 1
    from .ui import run
    return run(args.source, smoke_directory=args.smoke_test)


if __name__ == "__main__":
    raise SystemExit(main())

