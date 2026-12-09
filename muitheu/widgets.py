"""Shared native controls for the embroidery workspace."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import (QAbstractScrollArea, QApplication, QComboBox, QDoubleSpinBox, QFrame, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QStyle, QStyleOption, QToolButton, QVBoxLayout)


class ClickWheelGuard:
    """Wheel editing is intentional: click first; leaving/focus loss disarms it."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._wheel_armed = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.installEventFilter(self)
        editor = self.lineEdit() if hasattr(self, "lineEdit") else None
        if editor is not None:
            editor.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is not self and event.type() == QEvent.Type.Wheel:
            self.wheelEvent(event)
            return True
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._wheel_armed = True
        elif watched is self and event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
            self._wheel_armed = False
        elif watched is self and event.type() == QEvent.Type.FocusOut and event.reason() != Qt.FocusReason.PopupFocusReason:
            self._wheel_armed = False
        return super().eventFilter(watched, event)

    def wheelEvent(self, event):
        if self._wheel_armed and self.hasFocus():
            super().wheelEvent(event)
        else:
            # Route explicitly: embedded editors can otherwise swallow the page scroll.
            parent = self.parentWidget()
            while parent is not None:
                if isinstance(parent, QAbstractScrollArea):
                    viewport = parent.viewport()
                    local = QPointF(viewport.mapFromGlobal(event.globalPosition().toPoint()))
                    forwarded = QWheelEvent(local, event.globalPosition(), event.pixelDelta(), event.angleDelta(),
                                             event.buttons(), event.modifiers(), event.phase(), event.inverted())
                    QApplication.sendEvent(viewport, forwarded)
                    event.setAccepted(forwarded.isAccepted())
                    return
                parent = parent.parentWidget()
            event.ignore()


class FocusedDoubleSpinBox(ClickWheelGuard, QDoubleSpinBox):
    pass


class FocusedSpinBox(ClickWheelGuard, QSpinBox):
    pass


class FocusedComboBox(ClickWheelGuard, QComboBox):
    def hidePopup(self):
        super().hidePopup()
        # Windows can leave focus on the just-hidden popup. Restore the field
        # only while the explicit click is still armed; hover never arms it.
        if self._wheel_armed:
            self.setFocus(Qt.FocusReason.PopupFocusReason)


def label(text: str, kind: str = "", wrap=False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if kind:
        widget.setObjectName(kind)
    return widget


class ElidedLabel(QLabel):
    """Keep the full accessible text and tooltip while painting a one-line name."""
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setMinimumWidth(0)
        self.setMinimumHeight(22)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def paintEvent(self, event):
        painter = QPainter(self)
        option = QStyleOption()
        option.initFrom(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, self)
        painter.setFont(self.font())
        painter.setPen(self.palette().windowText().color())
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.contentsRect().width())
        painter.drawText(self.contentsRect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)
        self.setAccessibleName(text)


def button(text, callback=None, *, kind="", tooltip="", icon_name=None):
    widget = QPushButton(text)
    if callback:
        widget.clicked.connect(callback)
    if kind:
        widget.setObjectName(kind)
    if tooltip:
        widget.setToolTip(tooltip)
        widget.setAccessibleName(text or tooltip)
    if icon_name:
        widget.setIcon(action_icon(icon_name, "#ffffff" if kind == "primary" else "#52615a"))
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def number(minimum, maximum, value, suffix="", decimals=1, step=1):
    widget = FocusedDoubleSpinBox()
    widget.setRange(minimum, maximum)
    widget.setDecimals(decimals)
    widget.setSingleStep(step)
    widget.setSuffix(suffix)
    widget.setValue(value)
    widget.setKeyboardTracking(False)
    widget.setMinimumWidth(88)
    widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return widget


def field(layout, title, widget):
    text = label(title, "fieldLabel")
    text.setBuddy(widget)
    widget.setAccessibleName(title)
    layout.addRow(text, widget)


def vertical_field(title, widget):
    group = QVBoxLayout()
    group.setContentsMargins(0, 0, 0, 0)
    group.setSpacing(6)
    text = label(title, "fieldLabel")
    text.setBuddy(widget)
    widget.setAccessibleName(title)
    group.addWidget(text)
    group.addWidget(widget)
    return group


class CollapsibleSection(QFrame):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("advancedSection")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.toggle = QToolButton()
        self.toggle.setObjectName("disclosure")
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle.setAccessibleName(title)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.toggle)
        self.body = QFrame()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(8)
        layout.addWidget(self.body)
        self.body.hide()
        self.toggle.toggled.connect(self.set_expanded)

    def set_expanded(self, expanded):
        self.body.setVisible(expanded)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        if expanded:
            QTimer.singleShot(0, self.reveal_body)

    def reveal_body(self):
        parent = self.parentWidget()
        while parent is not None:
            if isinstance(parent, QScrollArea):
                parent.widget().layout().activate()
                parent.ensureWidgetVisible(self.body, 0, 12)
                break
            parent = parent.parentWidget()


def action_icon(name: str, color="#52615a", size=16) -> QIcon:
    """One 24-unit, 1.7-stroke icon family; no third-party brand marks."""
    pixmap = QPixmap(size*2, size*2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size*2/24, size*2/24)
    painter.setPen(QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    paths = {
        "open": [[(3, 7), (3, 20), (20, 20), (22, 10), (11, 10), (9, 7), (3, 7)], [(3, 7), (3, 4), (10, 4), (12, 6), (20, 6), (20, 10)]],
        "save": [[(4, 3), (17, 3), (21, 7), (21, 21), (3, 21), (3, 3), (4, 3)], [(7, 3), (7, 9), (16, 9), (16, 3)], [(7, 21), (7, 14), (17, 14), (17, 21)]],
        "export": [[(12, 3), (12, 15)], [(7, 10), (12, 15), (17, 10)], [(4, 15), (4, 21), (20, 21), (20, 15)]],
        "focus": [[(3, 4), (21, 4), (21, 20), (3, 20), (3, 4)], [(8, 4), (8, 20)], [(16, 4), (16, 20)]],
        "up": [[(12, 20), (12, 4)], [(6, 10), (12, 4), (18, 10)]],
        "down": [[(12, 4), (12, 20)], [(6, 14), (12, 20), (18, 14)]],
        "plus": [[(5, 12), (19, 12)], [(12, 5), (12, 19)]],
        "minus": [[(5, 12), (19, 12)]],
        "undo": [[(8, 5), (3, 10), (8, 15)], [(3, 10), (14, 10), (18, 12), (20, 16), (18, 20), (14, 21)]],
        "redo": [[(16, 5), (21, 10), (16, 15)], [(21, 10), (10, 10), (6, 12), (4, 16), (6, 20), (10, 21)]],
        "fit": [[(3, 8), (3, 3), (8, 3)], [(16, 3), (21, 3), (21, 8)], [(3, 16), (3, 21), (8, 21)], [(16, 21), (21, 21), (21, 16)]],
        "image": [[(3, 4), (21, 4), (21, 20), (3, 20), (3, 4)], [(3, 17), (9, 11), (13, 15), (17, 10), (21, 15)]],
    }
    for points in paths.get(name, []):
        path = QPainterPath()
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        painter.drawPath(path)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)
