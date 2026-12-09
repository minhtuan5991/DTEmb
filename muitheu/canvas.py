from __future__ import annotations

from math import ceil, floor, log10

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QWidget

from .models import StitchPlan
from .preview import StitchRenderer, preview_bounds


class StitchCanvas(QWidget):
    zoom_changed = Signal(float)
    open_requested = Signal()
    RULER = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 280)
        self.setAccessibleName("Mẫu thêu theo milimét. Ctrl nhấp chọn vùng hoặc nhóm chữ, kéo để dịch. Space kéo di chuyển khung; cuộn phóng to; Esc bỏ đánh dấu, phím 0 vừa mẫu.")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.plan: StitchPlan | None = None
        self._preview_bounds = None
        self.original, self.preview = QPixmap(), QPixmap()
        self.cad = QPixmap()
        self.mode = "stitches"
        self.show_jumps = False
        self.show_grid = True
        self.zoom = 1.0
        self.pan = QPointF()
        self.fit_target = "design"
        self._drag = None
        self._press = None
        self._jump_path = QPainterPath()
        self.playback_position = 0
        self.playback_total = 0
        self.playback_point = None
        self._playback_image = QImage()
        self._playback_cad_image = QImage()
        self._playback_renderers = ()
        self._playback_jump_path = QPainterPath()
        self._playback_command = 0
        self._playback_drawn = 0
        self._playback_previous = (0.0, 0.0)
        self.pending = False
        self.stale = False

    def set_plan(self, plan, original, preview, cad=None):
        self.plan, self.original, self.preview = plan, original, preview
        self.cad = cad if cad is not None else preview
        self._preview_bounds = preview_bounds(plan)
        self._jump_path = QPainterPath()
        previous = (0, 0)
        for command in plan.commands:
            if command.kind == "jump":
                self._jump_path.moveTo(*previous)
                self._jump_path.lineTo(command.x, command.y)
            previous = command.x, command.y
        self.playback_total = plan.stitch_count
        self.playback_position = self.playback_total
        self._playback_image = QImage()
        self._playback_renderers = ()
        self.playback_point = None
        self.pending = False
        self.stale = False
        self.update()

    def set_source(self, original):
        self.original = original
        self.plan = None
        self._preview_bounds = None
        self.playback_position = self.playback_total = 0
        self._playback_image = QImage()
        self._playback_renderers = ()
        self.playback_point = None
        self.pending = True
        self.stale = False
        self.update()

    def set_playback_position(self, position):
        """Reveal the actual exported command stream; seeking never regenerates stitches."""
        if self.plan is None:
            return
        position = max(0, min(int(position), self.playback_total))
        if position == self.playback_position:
            return
        self.playback_position = position
        if position == self.playback_total:
            self.playback_point = None
            self.update()
            return
        if self._playback_image.isNull() or position < self._playback_drawn:
            x0, y0, x1, y1 = self._preview_bounds
            ppm = self.preview.width()/(x1-x0)
            self._playback_renderers = (StitchRenderer(self.plan, ppm), StitchRenderer(self.plan, ppm, style="cad"))
            self._playback_jump_path = QPainterPath()
            self._playback_command = self._playback_drawn = 0
            self._playback_previous = (0.0, 0.0)
            self.playback_point = None
        while self._playback_drawn < position and self._playback_command < len(self.plan.commands):
            command = self.plan.commands[self._playback_command]
            previous = self._playback_previous
            for renderer in self._playback_renderers:
                renderer.command(command)
            if command.kind == "stitch":
                self._playback_drawn += 1
                self.playback_point = QPointF(command.x, command.y)
            elif command.kind == "jump":
                self._playback_jump_path.moveTo(*previous)
                self._playback_jump_path.lineTo(command.x, command.y)
            self._playback_previous = (command.x, command.y)
            self._playback_command += 1
        images = []
        for renderer in self._playback_renderers:
            frame = renderer.snapshot()
            images.append(QImage(frame.tobytes(), frame.width, frame.height, frame.width*4,
                                 QImage.Format.Format_RGBA8888).copy())
        self._playback_image, self._playback_cad_image = images
        self.update()

    def fit(self, target="design"):
        self.fit_target = target
        self.zoom, self.pan = 1.0, QPointF()
        self.zoom_changed.emit(self.zoom)
        self.update()

    def view_geometry(self):
        if self.plan is None:
            return None
        width = self.plan.settings.width_mm
        height = self.plan.artwork.height_mm(width)
        x0, y0, x1, y1 = self._preview_bounds
        extent_width, extent_height = x1-x0, y1-y0
        compare = self.mode == "compare"
        gap = 10.0 if compare else 0.0
        view_width = max(width, extent_width)*2+gap if compare else max(width, extent_width)
        view_height = max(height, extent_height)
        if self.fit_target == "hoop" and not compare:
            view_width = max(width, self.plan.settings.hoop_width_mm)
            view_height = max(height, self.plan.settings.hoop_height_mm)
        area = QRectF(self.rect()).adjusted(self.RULER+32, 52, -32, -30)
        scale = min(max(40, area.width())/view_width, max(40, area.height())/view_height)*self.zoom
        center = area.center()+self.pan
        world_center_x = 0 if compare or self.fit_target == "hoop" else (x0+x1)/2
        world_center_y = 0 if self.fit_target == "hoop" else (y0+y1)/2
        left = center.x()-(width+gap/2)*scale if compare else center.x()-(width/2+world_center_x)*scale
        top = center.y()-(height/2+world_center_y)*scale
        return {"scale": scale, "center": center, "left": left, "top": top,
                "width": width, "height": height, "gap": gap, "compare": compare, "area": area}

    def zoom_by(self, factor, anchor=None):
        geometry = self.view_geometry()
        previous = self.zoom
        self.zoom = min(8, max(0.25, self.zoom*factor))
        if geometry:
            anchor = anchor if anchor is not None else geometry["area"].center()
            ratio = self.zoom/previous
            center = geometry["center"]
            self.pan += (anchor-center)*(1-ratio)
        self.zoom_changed.emit(self.zoom)
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()*8
        if delta:
            self.zoom_by(1.0015**delta, event.position())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._drag = self._press = event.position()
            if self.plan:
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is not None and self.plan:
            self.pan += event.position()-self._drag
            self._drag = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        if self.plan is None and self.original.isNull() and self._press is not None and (event.position()-self._press).manhattanLength() < 5:
            self.open_requested.emit()
        self._drag = self._press = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, event):
        if self.plan:
            self.fit()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("Vừa mẫu", lambda: self.fit("design"))
        menu.addAction("Vừa khung máy", lambda: self.fit("hoop"))
        menu.exec(event.globalPos())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_0:
            self.fit()
        elif event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_by(1.2)
        elif event.key() == Qt.Key.Key_Minus:
            self.zoom_by(1/1.2)
        else:
            super().keyPressEvent(event)

    @staticmethod
    def _tick_step(scale):
        wanted = 48/max(0.01, scale)
        base = 10**floor(log10(wanted))
        return next(multiplier*base for multiplier in (1, 2, 5, 10) if multiplier*base >= wanted)

    def _draw_grid(self, painter, target, scale):
        step = max(5, self._tick_step(scale))
        painter.save()
        painter.setClipRect(target)
        painter.setPen(QPen(QColor("#e7eadd"), 0.7))
        for n in range(1, ceil(target.width()/scale/step)):
            x = target.left()+n*step*scale
            painter.drawLine(QPointF(x, target.top()), QPointF(x, target.bottom()))
        for n in range(1, ceil(target.height()/scale/step)):
            y = target.top()+n*step*scale
            painter.drawLine(QPointF(target.left(), y), QPointF(target.right(), y))
        painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#eef0ea"))
        if self.plan is None and not self.original.isNull():
            area = QRectF(self.rect()).adjusted(40, 56, -40, -32)
            factor = min(area.width()/self.original.width(), area.height()/self.original.height())
            size = self.original.size().toSizeF()*factor
            target = QRectF(area.center().x()-size.width()/2, area.center().y()-size.height()/2, size.width(), size.height())
            painter.fillRect(target, QColor("#fcfbf5"))
            painter.drawPixmap(target, self.original, QRectF(self.original.rect()))
            painter.setPen(QColor("#53684f"))
            painter.setFont(QFont("Segoe UI", 10))
            text = "Ảnh nguồn · Đang tạo đường mũi…" if self.pending else "Ảnh nguồn · Chưa có đường mũi"
            painter.drawText(QRectF(16, 14, self.width()-32, 26), Qt.AlignmentFlag.AlignCenter, text)
            return
        if self.plan is None:
            center = self.rect().center()
            painter.setPen(QPen(QColor("#a7b69f"), 1.3, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(QRectF(center.x()-160, center.y()-90, 320, 180), 8, 8)
            painter.setPen(QColor("#2d4b39"))
            painter.setFont(QFont("Segoe UI", 15, QFont.Weight.DemiBold))
            painter.drawText(QRectF(center.x()-160, center.y()-28, 320, 32), Qt.AlignmentFlag.AlignCenter, "Kéo ảnh PNG vào đây")
            painter.setFont(QFont("Segoe UI", 10))
            painter.setPen(QColor("#5e6e64"))
            painter.drawText(QRectF(center.x()-160, center.y()+12, 320, 26), Qt.AlignmentFlag.AlignCenter, "hoặc nhấn để chọn ảnh")
            return
        geometry = self.view_geometry()
        scale, left, top = geometry["scale"], geometry["left"], geometry["top"]
        width, height, compare = geometry["width"], geometry["height"], geometry["compare"]
        center = geometry["center"]
        painter.save()
        painter.setClipRect(self.rect().adjusted(self.RULER, self.RULER, 0, 0))
        if not compare:
            hoop = QRectF(left+width*scale/2-self.plan.settings.hoop_width_mm*scale/2,
                          top+height*scale/2-self.plan.settings.hoop_height_mm*scale/2,
                          self.plan.settings.hoop_width_mm*scale, self.plan.settings.hoop_height_mm*scale)
            painter.setPen(QPen(QColor("#cdd5c6"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(hoop, 10, 10)
        items = [(left, self.original if self.mode == "original" or compare else self.cad if self.mode == "cad" else self.preview,
                  "Ảnh gốc" if self.mode == "original" or compare else "Đường kim · CAD" if self.mode == "cad" else "Sợi nổi · 40 wt")]
        if compare:
            items.append((center.x()+geometry["gap"]*scale/2, self.preview, "Sợi nổi · 40 wt"))
        for index, (x, pixmap, title) in enumerate(items):
            target = QRectF(x, top, width*scale, height*scale)
            painter.fillRect(target.translated(0, 2), QColor("#dfe5d7"))
            painter.fillRect(target, QColor(self.plan.artwork.design_info.get('fabric_color',"#fcfbf5")))
            if self.show_grid:
                self._draw_grid(painter, target, scale)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            is_stitch_view = self.mode in ("stitches", "cad") or (compare and index == 1)
            playing = self.playback_position < self.playback_total and is_stitch_view
            if is_stitch_view:
                x0, y0, x1, y1 = self._preview_bounds
                image_target = QRectF(x+(x0+width/2)*scale, top+(y0+height/2)*scale,
                                      (x1-x0)*scale, (y1-y0)*scale)
            else:
                image_target = target
            if playing and not self._playback_image.isNull():
                frame = self._playback_cad_image if self.mode == "cad" else self._playback_image
                painter.drawImage(image_target, frame, QRectF(frame.rect()))
            else:
                painter.drawPixmap(image_target, pixmap, QRectF(pixmap.rect()))
            painter.setPen(QPen(QColor("#d4dccd"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(target)
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Medium))
            painter.setPen(QColor("#53684f"))
            painter.drawText(QRectF(x, top-26, width*scale, 20), Qt.AlignmentFlag.AlignCenter, title)
            if self.show_jumps and is_stitch_view:
                painter.save()
                painter.translate(x+width*scale/2, top+height*scale/2)
                painter.scale(scale, scale)
                pen = QPen(QColor("#ae6334"), 1, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.drawPath(self._playback_jump_path if playing else self._jump_path)
                painter.restore()
            if playing and self.playback_point is not None:
                point = QPointF(x+(self.playback_point.x()+width/2)*scale,
                                top+(self.playback_point.y()+height/2)*scale)
                painter.setPen(QPen(QColor("#ffffff"), 1.5))
                painter.setBrush(QColor("#285b4b"))
                painter.drawEllipse(point, 4, 4)
        painter.restore()
        ruler = self.RULER
        painter.fillRect(0, 0, self.width(), ruler, QColor("#fafbf7"))
        painter.fillRect(0, 0, ruler, self.height(), QColor("#fafbf7"))
        painter.setPen(QPen(QColor("#d5ddd0"), 1))
        painter.drawLine(ruler, ruler-1, self.width(), ruler-1)
        painter.drawLine(ruler-1, ruler, ruler-1, self.height())
        painter.setFont(QFont("Segoe UI", 8))
        step = self._tick_step(scale)
        for origin, length, horizontal in ((left, self.width(), True), (top, self.height(), False)):
            first = floor((ruler-origin)/scale/step)
            last = ceil((length-origin)/scale/step)
            for n in range(first, last+1):
                value = n*step
                coordinate = origin+value*scale
                if coordinate <= ruler or coordinate >= length:
                    continue
                painter.setPen(QColor("#a5b29e"))
                if horizontal:
                    painter.drawLine(QPointF(coordinate, ruler-7), QPointF(coordinate, ruler-1))
                else:
                    painter.drawLine(QPointF(ruler-7, coordinate), QPointF(ruler-1, coordinate))
                painter.setPen(QColor("#63715b"))
                rect = QRectF(coordinate-18, 3, 36, 18) if horizontal else QRectF(1, coordinate-9, 23, 18)
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{value:g}")
        painter.setPen(QColor("#63715b"))
        painter.drawText(QRectF(0, 0, ruler, ruler), Qt.AlignmentFlag.AlignCenter, "mm")
        if self.pending:
            painter.fillRect(self.rect().adjusted(ruler, ruler, 0, 0), QColor(247, 249, 242, 100))
            box = QRectF(self.width()/2-115, self.height()/2-21, 230, 42)
            painter.setPen(QPen(QColor("#c9d8bf"), 1))
            painter.setBrush(QColor("#ffffff"))
            painter.drawRoundedRect(box, 6, 6)
            painter.setPen(QColor("#285b4b"))
            painter.setFont(QFont("Segoe UI", 10))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "Đang cập nhật · bản xem trước cũ" if self.stale else "Đang tính lại mẫu…")
        elif self.stale:
            box=QRectF(self.RULER+12,self.RULER+8,min(330,self.width()-self.RULER-24),30)
            painter.fillRect(box,QColor("#fff4df"));painter.setPen(QColor("#8d5721"))
            painter.drawText(box,Qt.AlignmentFlag.AlignCenter,"Bản xem trước cũ · chưa thể xuất")
