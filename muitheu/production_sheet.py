"""A printable run-sheet, separate from the optional flat-color vector PDF."""
from __future__ import annotations

import os
from pathlib import Path
from threading import Event, Lock
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import APP_NAME, APP_TITLE, __version__
from .artwork import check_cancel
from .models import DigitizeError, StitchPlan
from .preview import render_preview

_FONT_LOCK = Lock()


def _fonts() -> tuple[str, str]:
    with _FONT_LOCK:
        if "MuiTheuPDF" not in pdfmetrics.getRegisteredFontNames():
            windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            candidates = [
                (windows_fonts / "segoeui.ttf", windows_fonts / "segoeuib.ttf"),
                (windows_fonts / "arial.ttf", windows_fonts / "arialbd.ttf"),
                (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                 Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
            ]
            pair = next(((normal, bold) for normal, bold in candidates if normal.is_file() and bold.is_file()), None)
            if pair is None:
                raise DigitizeError("Không tìm thấy font Unicode để tạo phiếu PDF. Cần Segoe UI hoặc Arial trên Windows.")
            pdfmetrics.registerFont(TTFont("MuiTheuPDF", str(pair[0])))
            pdfmetrics.registerFont(TTFont("MuiTheuPDF-Bold", str(pair[1])))
            pdfmetrics.registerFontFamily("MuiTheuPDF", normal="MuiTheuPDF", bold="MuiTheuPDF-Bold")
    return "MuiTheuPDF", "MuiTheuPDF-Bold"


def production_summary(plan: StitchPlan, assumed_spm: int = 700) -> dict:
    if type(assumed_spm) is not int or not 100 <= assumed_spm <= 1500:
        raise DigitizeError("Tốc độ giả định để ước tính thời gian phải từ 100 đến 1.500 mũi/phút.")
    x0, y0, x1, y1 = plan.bounds
    return {
        "design_width_mm": plan.settings.width_mm,
        "design_height_mm": plan.artwork.height_mm(plan.settings.width_mm),
        "stitch_width_mm": round(x1 - x0, 3),
        "stitch_height_mm": round(y1 - y0, 3),
        "hoop_width_mm": plan.settings.hoop_width_mm,
        "hoop_height_mm": plan.settings.hoop_height_mm,
        "stitches": plan.stitch_count,
        "color_changes": plan.color_changes,
        "thread_stops": len(plan.layers),
        "assumed_spm": assumed_spm,
        "estimated_needle_minutes": round(plan.stitch_count / assumed_spm, 2),
        "time_estimate_excludes": ["đổi và cắt chỉ", "tăng giảm tốc", "căn khung và thao tác máy"],
        "engine_info": dict(getattr(plan, "engine_info", {}) or {}),
    }


def write_production_sheet(plan: StitchPlan, path: str | Path, *, preview_path: str | Path | None = None,
                           formats: tuple[str, ...] = (), assumed_spm: int = 700,
                           cancel: Event | None = None) -> dict:
    """Use the actual stitch preview and data from the same plan being exported."""
    check_cancel(cancel)
    info = production_summary(plan, assumed_spm)
    regular, bold = _fonts()
    ink = colors.HexColor("#203c35")
    muted = colors.HexColor("#62726b")
    pale = colors.HexColor("#f1f5f0")
    border = colors.HexColor("#d9e1d8")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle("RunTitle", fontName=bold, fontSize=20, leading=25, textColor=ink, spaceAfter=5*mm))
    styles.add(ParagraphStyle("RunBody", fontName=regular, fontSize=8.5, leading=12, textColor=ink, spaceAfter=2*mm))
    styles.add(ParagraphStyle("RunSmall", fontName=regular, fontSize=7.5, leading=10.5, textColor=muted, spaceAfter=2*mm))
    styles.add(ParagraphStyle("RunHeading", fontName=bold, fontSize=11, leading=15, textColor=ink, spaceBefore=4*mm, spaceAfter=2*mm))
    styles.add(ParagraphStyle("RunCell", fontName=regular, fontSize=8, leading=11, textColor=ink, alignment=TA_LEFT, wordWrap="CJK"))
    styles.add(ParagraphStyle("RunHeader", fontName=bold, fontSize=8, leading=11, textColor=ink))

    def paragraph(text, style="RunBody"):
        return Paragraph(escape(str(text)).replace("\n", "<br/>"), styles[style])

    document = SimpleDocTemplate(str(path), pagesize=A4, rightMargin=14*mm, leftMargin=14*mm,
                                 topMargin=15*mm, bottomMargin=17*mm, pageCompression=1, invariant=1,
                                 title=f"Phiếu sản xuất - {plan.artwork.source_name}", author=APP_NAME)
    story = [paragraph(APP_NAME+" / Phiếu sản xuất", "RunTitle"),
             paragraph(plan.artwork.source_name),
             paragraph("Ảnh bên dưới được dựng từ cùng danh sách mũi dùng để ghi file máy. Hình được thu phóng để vừa trang; không dùng làm rập tỷ lệ 1:1.", "RunSmall")]
    if preview_path is not None:
        preview_image = Image(str(preview_path))
    else:
        import io
        buffer = io.BytesIO()
        render_preview(plan, cancel=cancel).save(buffer, format="PNG")
        buffer.seek(0)
        preview_image = Image(buffer)
    factor = min(76*mm/preview_image.imageWidth, 85*mm/preview_image.imageHeight)
    preview_image.drawWidth = preview_image.imageWidth * factor
    preview_image.drawHeight = preview_image.imageHeight * factor
    preview_image.hAlign = "CENTER"
    engine = info["engine_info"]
    engine_name = engine.get("name") or ("ZigZag" if getattr(plan.settings, "engine", "native") == "zigzag" else "Tatami nội bộ")
    if engine.get("version"):
        engine_name += f" {engine['version']}"
    facts = [
        ("Kích thước thiết kế", f"{info['design_width_mm']:g} × {info['design_height_mm']:.1f} mm"),
        ("Biên mũi thực tế", f"{info['stitch_width_mm']:g} × {info['stitch_height_mm']:g} mm"),
        ("Khung được chọn", f"{info['hoop_width_mm']:g} × {info['hoop_height_mm']:g} mm"),
        ("Số mũi kim", f"{plan.stitch_count:,}"),
        ("Cuộn / đổi màu", f"{len(plan.layers)} / {plan.color_changes}"),
        ("Thời gian đâm kim", f"≈ {info['estimated_needle_minutes']:g} phút @ {assumed_spm} mũi/phút"),
        ("Bộ tạo mũi", engine_name),
        ("File máy", ", ".join(fmt.upper() for fmt in formats) or "Theo bộ xuất đã chọn"),
    ]
    facts_table = Table([[paragraph(a, "RunCell"), paragraph(b, "RunCell")] for a, b in facts], colWidths=[37*mm, 58*mm])
    facts_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5*mm),
                                    ("TEXTCOLOR", (0, 0), (0, -1), muted), ("LINEBELOW", (0, 0), (-1, -1), 0.3, border)]))
    overview = Table([[preview_image, facts_table]], colWidths=[82*mm, 100*mm])
    overview.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (0, 0), (0, 0), 0.5, border),
                                 ("LEFTPADDING", (0, 0), (0, 0), 3*mm), ("RIGHTPADDING", (0, 0), (0, 0), 3*mm)]))
    story.extend([overview, Spacer(1, 3*mm), paragraph(
        f"Ước tính = {plan.stitch_count:,} mũi / {assumed_spm} mũi/phút cố định; chưa cộng thời gian đổi/cắt chỉ, tăng giảm tốc, căn khung và thao tác máy.", "RunSmall"),
        paragraph("Thứ tự chỉ", "RunHeading")])
    rows = [[paragraph(text, "RunHeader") for text in ("Lượt", "Màu", "Tên chỉ", "Mã chỉ", "HEX nguồn", "Số mũi")]]
    for order, layer in enumerate(plan.layers, 1):
        check_cancel(cancel)
        rows.append([paragraph(order, "RunCell"), "", paragraph(layer.name, "RunCell"),
                     paragraph(layer.code or "-", "RunCell"), paragraph(layer.color.upper(), "RunCell"),
                     paragraph(f"{plan.layer_stitches(layer.id):,}", "RunCell")])
    palette = Table(rows, colWidths=[12*mm, 12*mm, 60*mm, 35*mm, 28*mm, 35*mm], repeatRows=1, hAlign="LEFT")
    commands = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, 0), pale),
                ("TOPPADDING", (0, 0), (-1, -1), 2*mm), ("BOTTOMPADDING", (0, 0), (-1, -1), 2*mm),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, border), ("LINEBELOW", (0, 1), (-1, -1), 0.3, border)]
    for row, layer in enumerate(plan.layers, 1):
        commands.extend([("BACKGROUND", (1, row), (1, row), colors.HexColor(layer.color)),
                         ("BOX", (1, row), (1, row), 0.3, border)])
    palette.setStyle(TableStyle(commands))
    story.append(palette)
    if "dst" in formats or "exp" in formats:
        story.append(paragraph("DST/EXP không lưu màu RGB của cuộn chỉ. Dùng thứ tự và mã trong phiếu này hoặc bảng CSV để nạp chỉ.", "RunSmall"))
    if "jef" in formats:
        story.append(paragraph("JEF ánh xạ màu sang bảng màu Janome gần nhất; màu nhúng có thể khác HEX nguồn trên phiếu. Đối chiếu CSV và cuộn chỉ thực tế.", "RunSmall"))
    story.extend([paragraph("Kiểm tra trước khi chạy máy", "RunHeading"),
                  paragraph("Chưa nghiệm thu bằng phần mềm xưởng hoặc thêu thử. Kiểm tra khung thực tế, thứ tự cuộn chỉ, lệnh cắt và thêu mẫu trên đúng vải/lớp lót trước khi sản xuất.", "RunSmall")])
    from .preflight import inspect_plan
    issues=inspect_plan(plan,cancel=cancel)
    counts={severity:sum(i.severity==severity for i in issues) for severity in ("error","warning","notice")}
    info["preflight_counts"]=counts
    story.append(paragraph(f"Kiểm tra đường kim: {counts['error']} lỗi, {counts['warning']} cảnh báo, {counts['notice']} lưu ý. Mô hình phủ sợi 0,38 mm; không dự đoán độ co vải.","RunSmall"))
    for issue in issues[:20]:
        story.append(paragraph(f"• {issue.title}: {issue.detail}","RunSmall"))
    if len(issues)>20:story.append(paragraph(f"Còn {len(issues)-20} mục; xem đầy đủ tọa độ và vùng trong báo cáo JSON.","RunSmall"))
    for warning in dict.fromkeys(plan.warnings):
        story.append(paragraph(f"• {warning}", "RunSmall"))
    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(border)
        canvas.line(14*mm, 13*mm, A4[0]-14*mm, 13*mm)
        canvas.setFont(regular, 7)
        canvas.setFillColor(muted)
        canvas.drawString(14*mm, 9*mm, APP_TITLE+" / Phiếu từ dữ liệu mũi xuất")
        canvas.drawRightString(A4[0]-14*mm, 9*mm, f"Trang {doc.page}")
        canvas.restoreState()

    check_cancel(cancel)
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    check_cancel(cancel)
    return info
