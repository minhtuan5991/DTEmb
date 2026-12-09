"""Optional vector workspace. Opening/exporting it never alters the embroidery project."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event

from PySide6.QtCore import QPointF, QRectF, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFileDialog, QFrame,
                               QHBoxLayout, QHeaderView, QMessageBox, QProgressBar,
                               QScrollArea, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .models import Artwork
from .preview import png_bytes
from .theme import swatch
from .ui import Task
from .vector_export import export_vector_bundle, svg_bytes, vector_bundle_names
from .vectorize import VectorSettings, vectorize_image
from .widgets import ElidedLabel, FocusedComboBox, FocusedSpinBox, button, label, number, vertical_field


class VectorCanvas(QWidget):
    zoom_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(430, 320)
        self.setAccessibleName("So sánh ảnh nguồn và mảng màu vector. Cuộn để phóng to, kéo để di chuyển.")
        self.original = QPixmap()
        self.renderer = QSvgRenderer(self)
        self.mode = "compare"
        self.zoom = 1.0
        self.pan = QPointF()
        self._drag = None
        self.pending = False
        self.checker = QPixmap(32, 32)
        self.checker.fill(QColor("#ffffff"))
        texture = QPainter(self.checker)
        texture.fillRect(0, 0, 16, 16, QColor("#f0f2ec"))
        texture.fillRect(16, 16, 16, 16, QColor("#f0f2ec"))
        texture.end()

    def set_content(self, image, svg):
        self.original.loadFromData(image, "PNG")
        self.renderer.load(svg)
        self.pending = False
        self.fit()

    def fit(self):
        self.zoom, self.pan = 1.0, QPointF()
        self.zoom_changed.emit(self.zoom)
        self.update()

    def wheelEvent(self, event):
        old = self.zoom
        self.zoom = min(8, max(0.3, self.zoom*1.0015**event.angleDelta().y()))
        center = QPointF(self.width()/2, self.height()/2)+self.pan
        self.pan += (event.position()-center)*(1-self.zoom/old)
        self.zoom_changed.emit(self.zoom)
        self.update()
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self.pan += event.position()-self._drag
            self._drag = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None
        self.unsetCursor()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#eef0ea"))
        if self.original.isNull():
            painter.setPen(QColor("#52634f"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Mở ảnh PNG, JPG hoặc WebP để tạo mảng màu")
            return
        width, height = self.original.width(), self.original.height()
        compare = self.mode == "compare"
        gap = width*0.08 if compare else 0
        scale = min((self.width()-64)/(width*(2 if compare else 1)+gap), (self.height()-90)/height)*self.zoom
        center = QPointF(self.width()/2, self.height()/2+8)+self.pan
        left = center.x()-(width+gap/2)*scale if compare else center.x()-width*scale/2
        top = center.y()-height*scale/2
        items = [(left, "original" if self.mode == "original" or compare else "vector")]
        if compare:
            items.append((center.x()+gap*scale/2, "vector"))
        for x, kind in items:
            target = QRectF(x, top, width*scale, height*scale)
            painter.save()
            painter.setClipRect(target)
            # Checkerboard makes transparent holes distinguishable from white ink.
            painter.setBrushOrigin(QPointF(x, top))
            painter.fillRect(target, QBrush(self.checker))
            if kind == "original":
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawPixmap(target, self.original, QRectF(self.original.rect()))
            else:
                self.renderer.render(painter, target)
            painter.restore()
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#d4dccd"), 1))
            painter.drawRect(target)
            painter.setPen(QColor("#52634f"))
            painter.setFont(QFont("Segoe UI", 10))
            painter.drawText(QRectF(x, top-28, width*scale, 20), Qt.AlignmentFlag.AlignCenter,
                             "Ảnh nguồn" if kind == "original" else "Mảng màu vector")
        if self.pending:
            painter.fillRect(self.rect(), QColor(247, 249, 242, 145))
            painter.setPen(QColor("#285b4b"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Đang cân bằng mảng màu…")


class VectorDialog(QDialog):
    def __init__(self, artwork: Artwork | None = None, *, width_mm=80, parent=None, apply_validator=None):
        super().__init__(parent)
        from . import APP_TITLE
        self.setWindowTitle("Tạo mảng màu vector — "+APP_TITLE)
        self.setMinimumSize(980, 640)
        screen = self.screen().availableGeometry()
        self.resize(min(1240, screen.width()-40), min(820, screen.height()-40))
        self.setAcceptDrops(True)
        self.source = artwork.image.copy() if artwork else None
        self.source_metadata = artwork
        self.source_name = artwork.source_name if artwork else "Mảng màu"
        self.result = None
        self.use_result = False
        self.apply_validator = apply_validator
        self.token = 0
        self.cancel_event = Event()
        self.exporting = False
        self._closing = False
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.tasks = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self.build)
        self._make_ui(width_mm)
        if artwork and artwork.vector_info.get("settings"):
            try:
                settings = VectorSettings(**artwork.vector_info["settings"])
                settings.validate()
                self.auto_colors.setChecked(settings.automatic_colors)
                self.color_limit.setValue(settings.max_colors)
                self.detail_combo.setCurrentIndex(self.detail_combo.findData(settings.detail))
            except (TypeError, ValueError):
                pass
        if self.source is not None:
            self.schedule()

    def _make_ui(self, width_mm):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header = QFrame()
        header.setObjectName("header")
        head = QHBoxLayout(header)
        head.setContentsMargins(18, 12, 18, 12)
        head.addWidget(label("Tạo mảng màu vector", "heading"))
        head.addStretch()
        self.file_label = ElidedLabel(self.source_name)
        self.file_label.setMaximumWidth(350)
        head.addWidget(self.file_label, 1)
        self.open_button = button("Mở ảnh…", self.choose_image, icon_name="open")
        head.addWidget(self.open_button)
        root.addWidget(header)
        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        left = QVBoxLayout()
        left.setSpacing(0)
        toolbar = QFrame()
        toolbar.setObjectName("canvasToolbar")
        tools = QHBoxLayout(toolbar)
        tools.setContentsMargins(12, 8, 12, 8)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        for title, mode in (("So sánh", "compare"), ("Chỉ vector", "vector"), ("Ảnh nguồn", "original")):
            control = button(title, kind="viewTab")
            control.setCheckable(True)
            control.setChecked(mode == "compare")
            control.clicked.connect(lambda checked=False, selected=mode: self.set_mode(selected))
            self.mode_group.addButton(control)
            tools.addWidget(control)
        tools.addStretch()
        self.zoom_label = label("100%", "zoomValue")
        tools.addWidget(self.zoom_label)
        tools.addWidget(button("Vừa ảnh", lambda: self.canvas.fit(), kind="quiet"))
        left.addWidget(toolbar)
        self.canvas = VectorCanvas()
        self.canvas.zoom_changed.connect(lambda zoom: self.zoom_label.setText(f"{zoom:.0%}"))
        left.addWidget(self.canvas, 1)
        content.addLayout(left, 1)
        self.panel = QFrame()
        self.panel.setObjectName("rightDock")
        self.panel.setFixedWidth(270)
        side = QVBoxLayout(self.panel)
        side.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        options = QFrame()
        options.setObjectName("panelContent")
        form = QVBoxLayout(options)
        form.setContentsMargins(16, 18, 16, 18)
        form.setSpacing(12)
        form.addWidget(label("Cân bằng màu và mảng", "section"))
        self.auto_colors = QCheckBox("Tự cân bằng số màu")
        self.auto_colors.setChecked(True)
        form.addWidget(self.auto_colors)
        self.color_limit = FocusedSpinBox()
        self.color_limit.setRange(2, 16)
        self.color_limit.setValue(8)
        self.color_limit.setKeyboardTracking(False)
        form.addLayout(vertical_field("Giới hạn màu", self.color_limit))
        form.addWidget(label("Tự chọn ít màu hơn khi thêm màu không cải thiện đáng kể.", "muted", True))
        self.detail_combo = FocusedComboBox()
        for title, value in (("Ít mảng", "simple"), ("Cân bằng", "balanced"), ("Giữ chi tiết", "detailed")):
            self.detail_combo.addItem(title, value)
        self.detail_combo.setCurrentIndex(1)
        form.addLayout(vertical_field("Độ chi tiết mảng", self.detail_combo))
        self.width_spin = number(5, 500, width_mm, " mm")
        form.addLayout(vertical_field("Chiều rộng bản in", self.width_spin))
        self.size_label = label("Giữ tỷ lệ vùng có hình", "muted", True)
        form.addWidget(self.size_label)
        form.addWidget(label("Bảng màu kết quả", "section"))
        self.palette = QTreeWidget()
        self.palette.setHeaderLabels(["Màu", "Mảng"])
        self.palette.setRootIsDecorated(False)
        self.palette.setUniformRowHeights(True)
        self.palette.header().setStretchLastSection(False)
        self.palette.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.palette.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.palette.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.palette.setMinimumHeight(140)
        self.palette.setMaximumHeight(230)
        form.addWidget(self.palette)
        form.addWidget(label("SVG/PDF chứa mảng vector, giữ kích thước mm. Màu RGB; xưởng có thể chuyển profile theo quy trình in.", "muted", True))
        form.addStretch()
        scroll.setWidget(options)
        side.addWidget(scroll)
        content.addWidget(self.panel)
        root.addLayout(content, 1)
        footer = QFrame()
        footer.setObjectName("footer")
        bottom = QHBoxLayout(footer)
        bottom.setContentsMargins(16, 10, 16, 10)
        bottom.setSpacing(12)
        self.stats = label("Chưa có kết quả", "metric")
        bottom.addWidget(self.stats)
        self.message = ElidedLabel("")
        self.message.setObjectName("muted")
        bottom.addWidget(self.message, 1)
        self.progress = QProgressBar()
        self.progress.setFixedSize(70, 4)
        self.progress.setTextVisible(False)
        self.progress.hide()
        bottom.addWidget(self.progress)
        self.cancel_button = button("Hủy xử lý", self.cancel_work, kind="quiet")
        self.cancel_button.hide()
        bottom.addWidget(self.cancel_button)
        self.apply_button = button("Dùng cho mẫu thêu", self.apply_result)
        self.export_button = button("Xuất SVG/PDF", self.export_files, kind="primary", icon_name="export")
        self.apply_button.setEnabled(False)
        self.export_button.setEnabled(False)
        bottom.addWidget(self.apply_button)
        bottom.addWidget(self.export_button)
        root.addWidget(footer)
        self.auto_colors.toggled.connect(self.schedule)
        self.color_limit.valueChanged.connect(self.schedule)
        self.detail_combo.currentIndexChanged.connect(self.schedule)
        self.width_spin.valueChanged.connect(self.schedule)

    def settings(self):
        return VectorSettings(self.width_spin.value(), self.auto_colors.isChecked(), self.color_limit.value(), self.detail_combo.currentData())

    def set_mode(self, mode):
        self.canvas.mode = mode
        self.canvas.update()

    def choose_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Mở ảnh để tạo mảng màu", "", "Ảnh (*.png *.jpg *.jpeg *.webp)")
        if path:
            self.set_source(Path(path))

    def set_source(self, source):
        self.source = Path(source) if isinstance(source, (str, Path)) else source
        self.source_metadata = None
        self.source_name = self.source.stem if isinstance(self.source, Path) else "Mảng màu"
        self.file_label.setText(self.source_name)
        self.result = None
        self.canvas.original = QPixmap()
        self.schedule()

    def schedule(self, *_):
        if self.source is None or self.exporting or self._closing:
            return
        self.cancel_event.set()
        self.cancel_event = Event()
        self.token += 1
        self.apply_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.canvas.pending = True
        self.canvas.update()
        self.message.setText("Đang tạo lại mảng màu…")
        self.cancel_button.show()
        self.timer.start()

    def build(self):
        token, source, cancel, settings = self.token, self.source, self.cancel_event, self.settings()
        metadata, name = self.source_metadata, self.source_name
        def work(progress):
            result = vectorize_image(source, settings, name=name, cancel=cancel, progress=progress)
            if metadata is not None:
                result.artwork.original_size = metadata.original_size
                result.artwork.crop_box = metadata.crop_box
            return result, png_bytes(result.artwork.image), svg_bytes(result)
        task = Task(token, work)
        task.signals.done.connect(self.build_done)
        self.start_task(task)

    def start_task(self, task):
        self.tasks[task.token] = task
        task.signals.progress.connect(self.work_progress)
        task.signals.error.connect(self.work_error)
        task.signals.cancelled.connect(self.work_cancelled)
        task.signals.finished.connect(self.task_finished)
        self.pool.start(task)

    def task_finished(self, token):
        self.tasks.pop(token, None)
        if token == self.token and self.cancel_event.is_set() and not self._closing and self.cancel_button.isVisible():
            self.work_cancelled(token)

    def build_done(self, token, value):
        if token != self.token or self.cancel_event.is_set() or self._closing:
            return
        self.result, image, svg = value
        self.canvas.set_content(image, svg)
        self.stats.setText(f"{self.result.color_count} màu · {self.result.region_count} mảng")
        self.size_label.setText(f"Khổ {self.result.settings.width_mm:g} × {self.result.artwork.height_mm(self.result.settings.width_mm):.1f} mm")
        self.message.setText(" · ".join(self.result.warnings) or "Sẵn sàng xuất hoặc dùng cho mẫu thêu")
        self.palette.clear()
        for layer in self.result.artwork.layers:
            count = sum(region.layer_id == layer.id for region in self.result.artwork.regions)
            item = QTreeWidgetItem([layer.color.upper(), str(count)])
            item.setIcon(0, swatch(layer.color))
            self.palette.addTopLevelItem(item)
        self.apply_button.setEnabled(True)
        self.export_button.setEnabled(True)
        self.progress.hide()
        self.cancel_button.hide()

    def work_progress(self, token, value, text):
        if token == self.token and not self._closing:
            self.progress.setValue(value)
            self.progress.setVisible(value < 100)
            self.message.setText(text)

    def work_error(self, token, error):
        if token != self.token or self._closing:
            return
        was_exporting = self.exporting
        self.exporting = False
        self.panel.setEnabled(True)
        self.open_button.setEnabled(True)
        self.canvas.pending = False
        self.canvas.update()
        self.message.setText(error)
        self.progress.hide()
        self.cancel_button.hide()
        self.apply_button.setEnabled(was_exporting and self.result is not None)
        self.export_button.setEnabled(was_exporting and self.result is not None)

    def work_cancelled(self, token):
        self.work_error(token, "Đã hủy xử lý. Thay đổi thiết lập để tạo lại.")

    def cancel_work(self):
        self.timer.stop()
        self.cancel_event.set()
        if self.token not in self.tasks:
            self.work_cancelled(self.token)
        else:
            self.message.setText("Đang hủy xử lý…")

    def apply_result(self):
        if self.result is not None and self.apply_button.isEnabled():
            if self.apply_validator is not None and not self.apply_validator():
                return
            self.use_result = True
            self.accept()

    def export_files(self):
        if self.result is None or not self.export_button.isEnabled():
            return
        directory = QFileDialog.getExistingDirectory(self, "Chọn thư mục xuất SVG/PDF")
        if not directory:
            return
        from .export import bundle_directory
        names=vector_bundle_names(self.result)
        targets = [bundle_directory(directory,Path(names[0]).stem)/name for name in names]
        overwrite = any(path.exists() for path in targets)
        if overwrite:
            answer = QMessageBox.question(self, "Xác nhận ghi đè", "Bộ vector đã tồn tại. Ghi đè SVG/PDF, PNG xem trước và bảng màu?",
                                           QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.exporting = True
        self.panel.setEnabled(False)
        self.open_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.cancel_button.show()
        self.token += 1
        self.cancel_event = Event()
        cancel, result = self.cancel_event, self.result
        task = Task(self.token, lambda progress: export_vector_bundle(result, directory, overwrite=overwrite, cancel=cancel, progress=progress))
        task.signals.done.connect(self.export_done)
        self.start_task(task)

    def export_done(self, token, files):
        if token != self.token or self._closing:
            return
        self.exporting = False
        self.panel.setEnabled(True)
        self.open_button.setEnabled(True)
        self.apply_button.setEnabled(True)
        self.export_button.setEnabled(True)
        self.cancel_button.hide()
        self.progress.hide()
        self.message.setText("Đã xuất bộ vector: "+str(files[0].parent))
        QMessageBox.information(self, "Đã xuất file in vector", "\n".join(path.name for path in files))

    def reject(self):
        if self.exporting:
            QMessageBox.information(self, "Đang xuất vector", "Chờ xuất xong hoặc bấm Hủy xử lý trước khi đóng.")
            return
        self._closing = True
        self.timer.stop()
        self.cancel_event.set()
        if not self.pool.waitForDone(2000):
            QTimer.singleShot(100, self.reject)
            return
        super().reject()

    def closeEvent(self, event):
        event.ignore()
        self.reject()

    def dragEnterEvent(self, event):
        if not self.exporting and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            self.set_source(Path(urls[0].toLocalFile()))
