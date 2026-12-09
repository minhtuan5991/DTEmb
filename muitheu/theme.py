from PySide6.QtCore import Qt
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap

COLORS = {
    "ink": "#263b33", "muted": "#5e6e64", "green": "#285b4b", "paper": "#f7f8f5",
    "line": "#dce2db", "canvas": "#eef0ea", "amber": "#805820", "danger": "#9c3e30",
}

QSS = (Path(__file__).parent / "assets" / "workspace.qss").read_text(encoding="utf-8")


def configure_app(app):
    # Qt's offscreen plugin does not enumerate Windows fonts automatically.
    # Explicitly load the same installed font for screenshots and native runs.
    for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
        path = Path("C:/Windows/Fonts") / name
        if path.exists():
            QFontDatabase.addApplicationFont(str(path))
    app.setStyle("Fusion")
    # Native Windows may supply a dark palette even when QSS defines a light
    # workspace. Explicit roles also cover scroll contents and message boxes.
    palette = QPalette()
    for role, color in {
        QPalette.ColorRole.Window: "#f7f8f5", QPalette.ColorRole.WindowText: "#243e3b",
        QPalette.ColorRole.Base: "#ffffff", QPalette.ColorRole.AlternateBase: "#f3f6f0",
        QPalette.ColorRole.Text: "#243e3b", QPalette.ColorRole.Button: "#ffffff",
        QPalette.ColorRole.ButtonText: "#243e3b", QPalette.ColorRole.Highlight: "#285b4b",
        QPalette.ColorRole.HighlightedText: "#ffffff", QPalette.ColorRole.ToolTipBase: "#243e3b",
        QPalette.ColorRole.ToolTipText: "#ffffff", QPalette.ColorRole.PlaceholderText: "#687772",
        QPalette.ColorRole.Light: "#ffffff", QPalette.ColorRole.Mid: "#dce2db",
        QPalette.ColorRole.Dark: "#aab9ac",
    }.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setFont(QFont("Segoe UI", 10))
    assets = Path(__file__).parent / "assets"
    down = (assets / "chevron-down.svg").as_posix()
    up = (assets / "chevron-up.svg").as_posix()
    check = (assets / "check.svg").as_posix()
    right = (assets / "tree-closed.svg").as_posix()
    tree_down = (assets / "tree-open.svg").as_posix()
    app.setStyleSheet(QSS + f"""
        QCheckBox::indicator:checked, QTreeView::indicator:checked {{ image: url('{check}'); }}
        QTreeView::branch:closed:has-children {{ image: url('{right}'); }}
        QTreeView::branch:open:has-children {{ image: url('{tree_down}'); }}
        QComboBox::down-arrow {{ image: url('{down}'); width: 10px; height: 6px; }}
        QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 22px; height: 17px; border: none; }}
        QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 22px; height: 17px; border: none; }}
        QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url('{up}'); width: 10px; height: 6px; }}
        QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url('{down}'); width: 10px; height: 6px; }}
    """)


def swatch(color: str, size: int = 22) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#b8c6b8"), 1))
    painter.setBrush(QColor(color))
    painter.drawRoundedRect(1, 1, size-2, size-2, 5, 5)
    painter.end()
    return QIcon(pixmap)


def logo(size=52) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size/52, size/52)
    painter.setBrush(QColor("#285b4b"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(0, 0, 52, 52, 13, 13)
    painter.setPen(QPen(QColor("#f7f2df"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    path = QPainterPath()
    path.moveTo(14, 36)
    path.lineTo(14, 18)
    path.cubicTo(14, 12, 26, 12, 26, 19)
    path.lineTo(26, 32)
    path.cubicTo(26, 40, 39, 40, 39, 32)
    path.lineTo(39, 15)
    painter.drawPath(path)
    painter.setPen(QPen(QColor("#d3ab60"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(21, 27, 33, 23)
    painter.end()
    return pixmap

