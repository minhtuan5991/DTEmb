"""Direct text placement over the actual lettering preview, with mm coordinates."""
from PySide6.QtCore import QPointF,QRectF,Qt,Signal
from PySide6.QtGui import QColor,QPainter,QPainterPath,QPen,QPixmap
from PySide6.QtWidgets import QApplication,QLabel

from .object_ops import polygons
from .selection import selection_bounds,clamped_delta


class LetteringPreview(QLabel):
    translated=Signal(float,float)

    def __init__(self,parent=None):
        super().__init__('Đang dựng chữ…',parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter);self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Xem trước chữ thêu. Ctrl nhấp chọn chữ; kéo để dịch; Esc bỏ chọn.')
        self.full_image=QPixmap();self.placement=None;self.selected=False;self.press=None;self.delta=QPointF();self.dragging=False

    def set_preview(self,pixmap):self.full_image=pixmap;self._rescale()
    def _rescale(self):
        if not self.full_image.isNull():
            super().setPixmap(self.full_image.scaled(self.size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
    def resizeEvent(self,event):super().resizeEvent(event);self._rescale()

    def set_placement(self,artwork,settings,ids,crop,ppm,bounds):
        self.placement=(artwork,settings,[r for r in artwork.regions if r.id in ids],crop,ppm,bounds)
        self.press=None;self.delta=QPointF();self.dragging=False;self.update()

    def image_rect(self):
        pixmap=self.pixmap()
        if pixmap is None or pixmap.isNull():return QRectF()
        center=QRectF(self.contentsRect()).center()
        return QRectF(center.x()-pixmap.width()/2,center.y()-pixmap.height()/2,pixmap.width(),pixmap.height())

    def source_screen(self,x,y):
        art,cfg,_,crop,ppm,bounds=self.placement;rect=self.image_rect()
        sx=rect.width()/(crop[2]-crop[0]);sy=rect.height()/(crop[3]-crop[1]);factor=cfg.width_mm/art.image.width
        return QPointF(rect.left()+((x*factor-cfg.width_mm/2-bounds[0])*ppm-crop[0])*sx,
                       rect.top()+((y*factor-art.height_mm(cfg.width_mm)/2-bounds[1])*ppm-crop[1])*sy)

    def group_rect(self):
        if not self.placement or not self.placement[2] or self.image_rect().isEmpty():return QRectF()
        x0,y0,x1,y1=selection_bounds(self.placement[2]);return QRectF(self.source_screen(x0,y0),self.source_screen(x1,y1))

    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton and self.placement:
            hit=self.group_rect().adjusted(-5,-5,5,5).contains(event.position())
            if hit and (self.selected or event.modifiers()&Qt.KeyboardModifier.ControlModifier):
                self.selected=True;self.press=event.position();self.delta=QPointF();self.dragging=False
                self.setFocus();self.setCursor(Qt.CursorShape.ClosedHandCursor);self.update();event.accept();return
            self.selected=False;self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self.press is not None and event.buttons()&Qt.MouseButton.LeftButton:
            delta=event.position()-self.press
            if not self.dragging and delta.manhattanLength()<QApplication.startDragDistance():return
            self.dragging=True
            art,cfg,regions,crop,ppm,_=self.placement;rect=self.image_rect();factor=cfg.width_mm/art.image.width
            dx,dy=clamped_delta(art,regions,delta.x()*(crop[2]-crop[0])/rect.width()/ppm/factor,
                               delta.y()*(crop[3]-crop[1])/rect.height()/ppm/factor)
            self.move_mm=(dx*factor,dy*factor)
            self.delta=QPointF(dx*factor*ppm*rect.width()/(crop[2]-crop[0]),dy*factor*ppm*rect.height()/(crop[3]-crop[1]))
            self.update();event.accept();return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton and self.press is not None:
            moved=self.dragging;self.press=None;self.dragging=False;self.setCursor(Qt.CursorShape.OpenHandCursor)
            if moved:self.translated.emit(*self.move_mm)
            self.delta=QPointF();self.update();event.accept();return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape and (self.selected or self.press is not None):
            self.selected=False;self.press=None;self.dragging=False;self.delta=QPointF();self.update();return
        arrows={Qt.Key.Key_Left:(-1,0),Qt.Key.Key_Right:(1,0),Qt.Key.Key_Up:(0,-1),Qt.Key.Key_Down:(0,1)}
        if self.selected and self.placement and event.key() in arrows:
            dx,dy=arrows[event.key()];step=1 if event.modifiers()&Qt.KeyboardModifier.ShiftModifier else .1
            art,cfg,regions,*_=self.placement;factor=cfg.width_mm/art.image.width
            dx,dy=clamped_delta(art,regions,dx*step/factor,dy*step/factor)
            self.translated.emit(dx*factor,dy*factor);return
        super().keyPressEvent(event)

    def paintEvent(self,event):
        super().paintEvent(event)
        if not self.selected or not self.placement:return
        painter=QPainter(self);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen=QPen(QColor('#087e97'),1.5,Qt.PenStyle.DashLine);painter.setPen(pen);painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.group_rect().translated(self.delta).adjusted(-3,-3,3,3))
        if self.dragging:
            painter.setBrush(QColor(8,126,151,45))
            for region in self.placement[2]:
                path=QPainterPath();path.setFillRule(Qt.FillRule.OddEvenFill)
                for polygon in polygons(region.geometry_px):
                    for ring in (polygon.exterior,*polygon.interiors):
                        coords=list(ring.coords);path.moveTo(self.source_screen(*coords[0])+self.delta)
                        for point in coords[1:]:path.lineTo(self.source_screen(*point)+self.delta)
                        path.closeSubpath()
                painter.drawPath(path)
        painter.end()
