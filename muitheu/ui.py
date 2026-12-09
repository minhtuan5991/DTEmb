from __future__ import annotations

import logging
import os
import sys
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event
from uuid import uuid4

from PySide6.QtCore import (QObject, QRunnable, QSignalBlocker, QThreadPool, QTimer,
                            QUrl, Qt, Signal)
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QDialog, QDialogButtonBox,
                               QFileDialog, QHBoxLayout, QInputDialog, QLineEdit, QMainWindow, QMessageBox,
                               QTreeWidgetItem, QVBoxLayout, QScrollArea, QWidget, QFrame)

from . import APP_NAME, APP_TITLE, __version__
from .artwork import load_artwork
from .export import FORMATS, bundle_directory, bundle_names, export_bundle, output_stem
from .models import Artwork, Cancelled, DigitizeError, Layer, Settings, StitchPlan
from .preview import png_bytes, render_preview
from .project import load_project, save_project
from .samples import badge, holes
from .engines import generate_plan
from .editor import EditorMixin
from .product_window import ProductivityMixin
from .theme import configure_app, logo, swatch


from .widgets import label, button


class TaskSignals(QObject):
    prepared = Signal(int, object)
    done = Signal(int, object)
    error = Signal(int, str)
    cancelled = Signal(int)
    progress = Signal(int, int, str)
    finished = Signal(int)


class Task(QRunnable):
    def __init__(self, token, function):
        super().__init__()
        self.token, self.function = token, function
        self.signals = TaskSignals()

    def run(self):
        try:
            value = self.function(lambda percent, message: self.signals.progress.emit(self.token, percent, message))
            self.signals.done.emit(self.token, value)
        except Cancelled:
            self.signals.cancelled.emit(self.token)
        except Exception as exc:
            logging.exception("Task failed")
            self.signals.error.emit(self.token, str(exc))
        finally:
            self.signals.finished.emit(self.token)


class ExportDialog(QDialog):
    def __init__(self, plan, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Xuất bộ file cho xưởng")
        self.setMinimumSize(500,480)
        screen=QApplication.primaryScreen()
        self.resize(560,max(480,min(720,screen.availableGeometry().height()-90 if screen else 700)))
        root=QVBoxLayout(self);root.setContentsMargins(20,18,20,18);root.setSpacing(14)
        self.content_scroll=QScrollArea();self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        content=QWidget();self.content_scroll.setWidget(content);root.addWidget(self.content_scroll,1)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(6,4,10,6)
        layout.setSpacing(14)
        layout.addWidget(label("Xuất bộ file", "heading"))
        layout.addWidget(label(f"{plan.artwork.source_name} · {plan.settings.width_mm:g} mm · "
                               f"{plan.stitch_count:,} mũi".replace(",", "."), "muted", True))
        titles = {"dst": "DST · Tajima / máy công nghiệp", "pes": "PES · Brother / Baby Lock",
                  "exp": "EXP · Melco / Bernina", "jef": "JEF · Janome", "vp3": "VP3 · Husqvarna / Pfaff"}
        self.format_checks = {}
        for fmt in FORMATS:
            control = QCheckBox(titles.get(fmt, fmt.upper()))
            control.setChecked(fmt in ("dst", "pes"))
            control.toggled.connect(self.valid)
            self.format_checks[fmt] = control
            setattr(self, fmt, control)
            layout.addWidget(control)
        layout.addWidget(label("Luôn kèm phiếu sản xuất PDF, ảnh mô phỏng PNG, bảng chỉ CSV và báo cáo kiểm tra JSON.", "muted", True))
        layout.addWidget(label("DST cần bảng chỉ kèm theo. Hãy mở file trong phần mềm của xưởng và thêu thử trên vải trước khi sản xuất.", "notice", True))
        issues = plan.preflight
        errors = sum(i.severity == "error" for i in issues)
        warnings = sum(i.severity == "warning" for i in issues)
        layout.addWidget(label(f"Kiểm tra đường kim: {errors} lỗi · {warnings} cảnh báo. Xem vị trí trong mục Kiểm tra trước xuất ở bảng chỉ.", "notice" if errors or warnings else "muted", True))
        layout.addWidget(label("Thư mục mẹ", "section"))
        directory = QHBoxLayout()
        self.path = QLineEdit(str(Path.home() / "Documents" / APP_NAME))
        self.path.setAccessibleName("Thư mục xuất file")
        directory.addWidget(self.path, 1)
        directory.addWidget(button("Chọn…", self.browse))
        layout.addLayout(directory)
        self.folder_hint=label("", "muted", True)
        self.folder_stem=output_stem(plan)
        layout.addWidget(self.folder_hint)
        controls = QDialogButtonBox()
        cancel = controls.addButton("Hủy", QDialogButtonBox.ButtonRole.RejectRole)
        self.confirm = controls.addButton("Xuất bộ file", QDialogButtonBox.ButtonRole.AcceptRole)
        self.confirm.setObjectName("primary")
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        self.path.textChanged.connect(self.valid)
        root.addWidget(controls)
        self.valid()

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, "Chọn thư mục xuất", self.path.text())
        if path:
            self.path.setText(path)

    def valid(self):
        if hasattr(self,"folder_hint"):
            self.folder_hint.setText("Bộ file sẽ nằm chung trong thư mục mới:\n"+str(bundle_directory(self.path.text().strip(),self.folder_stem)))
        self.confirm.setEnabled(bool(self.path.text().strip()) and any(control.isChecked() for control in self.format_checks.values()))

    def formats(self):
        return tuple(fmt for fmt, widget in self.format_checks.items() if widget.isChecked())


class MainWindow(EditorMixin, ProductivityMixin, QMainWindow):
    def __init__(self, source: Path | None = None, *, demo=True):
        super().__init__()
        self.setWindowTitle(APP_TITLE+" — Xưởng số hóa")
        self.setWindowIcon(QIcon(logo(128)))
        self.resize(1440, 920)
        self.setMinimumSize(1000, 660)
        self.setAcceptDrops(True)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.tasks = {}
        self.token = 0
        self.cancel_event = Event()
        self.exporting = False
        self.artwork: Artwork | None = None
        self.plan: StitchPlan | None = None
        self._last_plan=None;self._last_plan_signature=None
        self.layers: list[Layer] = []
        self.pending_source = None
        self.pending_name = ""
        self.pending_pdf_page = 0
        self.resegment = False
        self.dirty = False
        self.project_path: Path | None = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self.build)
        self.playback_timer = QTimer(self)
        self.playback_timer.setInterval(40)
        self.playback_timer.timeout.connect(self.advance_playback)
        self._make_ui()
        self.init_editor()
        self._make_menu()
        from .update_ui import UpdateController
        self.updates=UpdateController(self)
        self.update_action=self.menuBar().actions()[-1].menu().addAction('Cập nhật phiên bản…',self.updates.show)
        if source:
            QTimer.singleShot(0, lambda: self.open_source(source))
        elif demo:
            QTimer.singleShot(0, self.open_demo)

    def _make_ui(self):
        from .workspace import build_workspace
        build_workspace(self)

    def arrange_inspectors(self, force=False):
        compact = self.width() < 1280
        if self._focus_mode:
            self.left_host.hide()
            self.right_host.hide()
            return
        if compact != self._compact_inspector or force:
            focused = QApplication.focusWidget()
            editing_thread = focused is not None and self.layer_panel.isAncestorOf(focused)
            if compact:
                self.sidebar_heading.hide()
                self.left_layout.removeWidget(self.sidebar)
                self.right_layout.removeWidget(self.layer_panel)
                if not self.inspector_tabs.count():
                    self.inspector_tabs.addTab(self.sidebar, "Thiết lập")
                    self.inspector_tabs.addTab(self.layer_panel, "Bảng chỉ")
                self.left_layout.addWidget(self.inspector_tabs)
                self.inspector_tabs.show()
                if editing_thread:
                    self.inspector_tabs.setCurrentWidget(self.layer_panel)
                self.left_host.setMinimumWidth(292)
                self.left_host.setMaximumWidth(320)
                self.right_host.hide()
                self.splitter.setSizes([292, max(360, self.width()-292), 0])
            else:
                self.sidebar_heading.show()
                while self.inspector_tabs.count():
                    self.inspector_tabs.removeTab(0)
                self.left_layout.removeWidget(self.inspector_tabs)
                self.inspector_tabs.hide()
                self.left_layout.addWidget(self.sidebar)
                self.right_layout.addWidget(self.layer_panel)
                self.sidebar.show()
                self.layer_panel.show()
                self.left_host.setMinimumWidth(264)
                self.left_host.setMaximumWidth(300)
                self.right_host.setMinimumWidth(280)
                self.right_host.setMaximumWidth(320)
                self.right_host.show()
                self.splitter.setSizes([264, max(360, self.width()-552), 288])
            self._compact_inspector = compact
        self.left_host.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_compact_inspector"):
            self.arrange_inspectors()

    def set_focus_mode(self, focused):
        self._focus_mode = focused
        self.focus_button.setChecked(focused)
        if hasattr(self, "focus_action"):
            self.focus_action.setChecked(focused)
        self.arrange_inspectors(force=not focused)
        if focused:
            self.canvas.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def toggle_grid(self, checked):
        self.canvas.show_grid = checked
        self.canvas.update()

    def set_message(self, text, tone="muted", *, visible=True):
        self.message.setObjectName(tone)
        self.message.setText(text)
        self.notice_frame.setProperty("tone", tone)
        for widget in (self.notice_frame, self.message):
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.message_detail.setVisible(tone in ("notice", "error"))
        self.retry_button.setVisible(tone == "error" and bool(self.artwork or self.pending_source))
        self.notice_frame.setVisible(bool(text) and visible)

    def show_message_details(self):
        if self.message.text():
            QMessageBox.information(self, "Kiểm tra mẫu thêu", self.message.text())

    def update_dimensions(self):
        if self.artwork is None:
            return
        width = self.width_spin.value()
        height = self.artwork.height_mm(width)
        self.height_text.setText(f"{height:.1f} mm")
        hoop_width, hoop_height = self.hoop_combo.currentData()
        fits = width <= hoop_width+1e-6 and height <= hoop_height+1e-6
        self.hoop_hint.setText("Mẫu nằm trong khung đã chọn." if fits else f"Mẫu cao {height:.1f} mm, vượt khung đã chọn.")
        self.hoop_hint.setObjectName("muted" if fits else "error")
        self.hoop_hint.style().unpolish(self.hoop_hint)
        self.hoop_hint.style().polish(self.hoop_hint)
        self.fit_hoop_button.setVisible(not fits)

    def choose_fitting_hoop(self):
        if self.artwork is None:
            return
        width = self.width_spin.value()
        height = self.artwork.height_mm(width)
        candidates = []
        for index in range(self.hoop_combo.count()):
            hoop_width, hoop_height = self.hoop_combo.itemData(index)
            if width <= hoop_width and height <= hoop_height:
                candidates.append((hoop_width*hoop_height, index))
        if candidates:
            self.hoop_combo.setCurrentIndex(min(candidates)[1])

    def _make_menu(self):
        menu = self.menuBar().addMenu("Tệp")
        for title, shortcut, callback in (("Mở ảnh…", "Ctrl+O", self.choose_png),
                                           ("Mở dự án…", "Ctrl+Shift+O", self.choose_project),
                                           ("Tạo mảng màu vector…", "Ctrl+Shift+V", self.open_vector_dialog),
                                           ("Lưu dự án", "Ctrl+S", self.save),
                                           ("Lưu dự án thành…", "Ctrl+Shift+S", lambda: self.save(save_as=True)),
                                           ("Xuất bộ file…", "Ctrl+E", self.export_dialog)):
            action = QAction(title, self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(callback)
            menu.addAction(action)
        edit_menu = self.menuBar().addMenu("Chỉnh sửa")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        edit_menu.addAction("Thuộc tính vùng…", self.show_object_properties)
        edit_menu.addAction("Kiểm tra trước xuất…", self.show_preflight)
        view_menu = self.menuBar().addMenu("Xem")
        self.view_actions = {}
        for index, (title, mode) in enumerate((("Sợi nổi", "stitches"), ("CAD", "cad"), ("Ảnh gốc", "original"), ("So sánh", "compare")), 1):
            action = QAction(title, self)
            action.setCheckable(True)
            action.setChecked(mode == "stitches")
            action.setShortcut(QKeySequence(f"Alt+{index}"))
            action.triggered.connect(lambda checked=False, selected=mode: self.set_mode(selected))
            view_menu.addAction(action)
            self.view_actions[mode] = action
        view_menu.addSeparator()
        self.focus_action = QAction("Ẩn bảng công cụ", self)
        self.focus_action.setCheckable(True)
        self.focus_action.setShortcut(QKeySequence("Ctrl+Shift+F"))
        self.focus_action.triggered.connect(self.focus_button.setChecked)
        view_menu.addAction(self.focus_action)
        self.make_productivity_menu(self.menuBar())
        help_menu = self.menuBar().addMenu("Trợ giúp")
        action = help_menu.addAction("Cách dùng & giới hạn")
        action.triggered.connect(self.help)

    def settings(self):
        w, h = self.hoop_combo.currentData()
        return Settings(width_mm=self.width_spin.value(), colors=self.colors_spin.value(),
                        row_spacing_mm=self.spacing_spin.value(), stitch_length_mm=self.length_spin.value(),
                        angle_deg=self.angle_spin.value(), min_area_mm2=self.area_spin.value(),
                        hoop_width_mm=w, hoop_height_mm=h, underlay=self.underlay_check.isChecked(),
                        lock_stitches=self.lock_check.isChecked(), trim_jumps=self.trim_check.isChecked(),
                        engine=self.engine_combo.currentData(), stitch_mode=self.stitch_mode_combo.currentData(),
                        pull_compensation_mm=self.pull_spin.value(), satin_spacing_mm=self.satin_spacing_spin.value(),
                        satin_max_length_mm=self.satin_length_spin.value(),
                        connector_policy="short" if self.connector_check.isChecked() else "legacy",
                        optimize_connections=self.optimize_check.isChecked(),seam_overlap_mm=self.seam_spin.value())

    def apply_settings(self, settings):
        pairs = ((self.width_spin, settings.width_mm), (self.colors_spin, settings.colors),
                 (self.spacing_spin, settings.row_spacing_mm), (self.length_spin, settings.stitch_length_mm),
                 (self.angle_spin, settings.angle_deg), (self.area_spin, settings.min_area_mm2),
                 (self.pull_spin, settings.pull_compensation_mm), (self.satin_spacing_spin, settings.satin_spacing_mm),
                 (self.satin_length_spin, settings.satin_max_length_mm),(self.seam_spin,settings.seam_overlap_mm))
        for widget, value in pairs:
            with QSignalBlocker(widget):
                widget.setValue(value)
        for widget, value in ((self.underlay_check, settings.underlay), (self.lock_check, settings.lock_stitches),
                              (self.trim_check, settings.trim_jumps), (self.connector_check, settings.connector_policy == "short"),
                              (self.optimize_check, settings.optimize_connections)):
            with QSignalBlocker(widget):
                widget.setChecked(value)
        dimensions = (settings.hoop_width_mm, settings.hoop_height_mm)
        with QSignalBlocker(self.hoop_combo):
            index = next((i for i in range(self.hoop_combo.count())
                          if tuple(self.hoop_combo.itemData(i)) == dimensions), -1)
            if index < 0:
                self.hoop_combo.addItem(f"{dimensions[0]:g} × {dimensions[1]:g} mm", dimensions)
                index = self.hoop_combo.count()-1
            self.hoop_combo.setCurrentIndex(index)
        for widget, value in ((self.engine_combo, settings.engine), (self.stitch_mode_combo, settings.stitch_mode)):
            with QSignalBlocker(widget):
                widget.setCurrentIndex(widget.findData(value))
        self.update_engine_controls()

    def update_engine_controls(self):
        engine = self.engine_combo.currentData()
        advanced = engine in ("zigzag", "inkstitch")
        self.pull_spin.setEnabled(not self.exporting)
        self.satin_spacing_spin.setEnabled(advanced and not self.exporting)
        self.satin_length_spin.setEnabled(advanced and not self.exporting)
        self.fabric_combo.setEnabled(not self.exporting)
        self.connector_check.setEnabled(engine != "zigzag" and not self.exporting)
        active = {layer.id for layer in self.layers if layer.enabled}
        unsupported = self.stitch_mode_combo.currentData() != "tatami"
        unsupported = unsupported or bool(self.artwork and any(region.layer_id in active and region.stitch_type not in ("inherit", "tatami")
                                                               for region in self.artwork.regions))
        self.advanced_engine_button.setVisible(not advanced and unsupported)
        if engine == "zigzag" and self.artwork:
            from .object_engine import needed
            self.advanced_engine_button.setVisible(needed(self.artwork, replace(self.settings(),seam_overlap_mm=0)))
        self.restore_tatami_button.setVisible(not advanced and unsupported)
        imported = bool(self.artwork and self.artwork.vector_info.get("direct_geometry"))
        self.colors_spin.setEnabled(not imported and not self.exporting)
        self.resegment_button.setEnabled(not imported and not self.exporting)
        self.resegment_button.setToolTip("Chỉnh các mảng đã nhập bằng công cụ Chọn, Sửa nút và Thuộc tính vùng."
                                        if imported else "Tách lại từ ảnh, đặt lại bảng chỉ và chỉnh sửa từng vùng trong phiên làm việc.")
        self.update_fabric_hint()

    def engine_changed(self, *_):
        self.update_engine_controls()
        self.changed()

    def update_fabric_hint(self, *_):
        from .presets import get_preset
        preset_id = self.fabric_combo.currentData()
        self.preset_button.setEnabled(bool(preset_id) and not self.exporting)
        if preset_id:
            preset = get_preset(preset_id)
            text = f"{preset.description}\nKim: {preset.needle_note}\nLót: {preset.stabilizer_note}\n{preset.recommendation_note}"
        else:
            text = "Chọn chất liệu để xem gợi ý kim và vật liệu lót. Các gợi ý cần thêu thử."
        self.fabric_hint.setText(text)

    def apply_fabric_preset(self):
        if self.exporting or not self.fabric_combo.currentData():
            return
        from .presets import get_preset
        preset = get_preset(self.fabric_combo.currentData())
        self.apply_settings(replace(self.settings(), **preset.settings_values(engine=self.engine_combo.currentData())))
        self.changed()

    def restore_native_settings(self):
        if self.exporting:
            return
        active = {layer.id for layer in self.layers if layer.enabled}
        if self.artwork:
            self.artwork = replace(self.artwork, regions=[replace(region, stitch_type="inherit")
                                                        if region.layer_id in active else region for region in self.artwork.regions])
        with QSignalBlocker(self.stitch_mode_combo):
            self.stitch_mode_combo.setCurrentIndex(self.stitch_mode_combo.findData("tatami"))
        self.changed()

    def retry_build(self):
        if not self.exporting and (self.artwork is not None or self.pending_source is not None):
            self.schedule()

    def changed(self, *_):
        self.update_engine_controls()
        if self.exporting or (self.artwork is None and self.pending_source is None):
            return
        self.record_edit()
        self.dirty = True
        self.source_state.setText("Thay đổi chưa lưu")
        self.update_dimensions()
        self.schedule()

    def color_count_changed(self, *_):
        if self.artwork and self.artwork.vector_info.get("direct_geometry") and self.pending_source is None:
            with QSignalBlocker(self.colors_spin):
                self.colors_spin.setValue(len(self.layers))
            return
        self.resegment = True
        self.changed()

    def refresh_segmentation(self):
        if self.exporting or self.artwork is None:
            return
        if self.artwork.vector_info.get("direct_geometry"):
            return
        self.resegment = True
        self.changed()

    def schedule(self):
        self.canvas.clear_issue()
        self.pause_playback()
        self.play_button.setEnabled(False)
        self.playback_slider.setEnabled(False)
        self.cancel_event.set()
        self.cancel_event = Event()
        self.token += 1
        self.plan = None
        self.editor_document()
        self.reset_playback()
        for metric in self.metrics:
            metric.setText("—")
        for index in range(self.tree.topLevelItemCount()):
            self.tree.topLevelItem(index).setText(1, "—")
        if self.pending_source is None and not self.resegment and self.canvas.plan is not None:
            self.canvas.stale=True
        elif not self.canvas.original.isNull():
            self.canvas.set_source(self.canvas.original)
            self._last_plan=None;self._last_plan_signature=None
        self.export_button.setEnabled(False)
        self.save_button.setEnabled(self.artwork is not None and self.pending_source is None and not self.resegment)
        self.canvas.pending = True
        self.canvas.update()
        self.work_label.setText("Đang tính lại đường mũi…")
        self.cancel_button.setVisible(True)
        self.cancel_button.setEnabled(True)
        self.set_message("", visible=False)
        self.timer.start()

    def build(self):
        if self.artwork is None and self.pending_source is None:
            return
        token, cancel, source = self.token, self.cancel_event, self.pending_source
        pdf_page = self.pending_pdf_page
        settings, layers = self.settings(), deepcopy(self.layers)
        artwork, resegment, source_name = deepcopy(self.artwork), self.resegment, self.pending_name
        previous,previous_signature=self._last_plan,self._last_plan_signature

        def work(progress):
            current_settings = settings
            progress(5, "Đang đọc các vùng hình…")
            if source is not None:
                if isinstance(source, Path) and source.suffix.lower() == ".muitheu":
                    art, current_settings = load_project(source)
                else:
                    art = load_artwork(source, settings.colors, cancel, source_name, pdf_page=pdf_page)
                    if art.vector_info.get("direct_geometry"):
                        original_width = art.vector_info["width_mm"]
                        width = max(5, min(500, original_width))
                        if width != original_width:
                            art.warnings.append(f"Vector gốc rộng {original_width:g} mm; đã đặt {width:g} mm trong giới hạn của app.")
                        current_settings = replace(settings, colors=len(art.layers), width_mm=width)
                current_layers = art.layers
            elif resegment:
                art = load_artwork(artwork.image, settings.colors, cancel, artwork.source_name)
                art.original_size, art.crop_box, art.source_path = artwork.original_size, artwork.crop_box, artwork.source_path
                current_layers = art.layers
            else:
                art, current_layers = artwork, layers
            original = png_bytes(art.image)
            if source is not None or resegment:
                task.signals.prepared.emit(token, (art, current_settings, deepcopy(current_layers), original))
            from .plan_cache import command_signature
            if source is None and not resegment and previous is not None and command_signature(art,current_settings,current_layers)==previous_signature:
                current_by_id={layer.id:layer for layer in current_layers}
                plan=replace(previous,artwork=art,settings=deepcopy(current_settings),
                             layers=[deepcopy(current_by_id[l.id]) for l in previous.layers],preflight=[],
                             engine_info=dict(previous.engine_info,reused_commands=True))
                progress(80,"Đang đổi màu xem trước từ đường kim đã có…")
            else:
                plan = generate_plan(art, current_settings, layers=current_layers, cancel=cancel, progress=progress)
            from .preflight import inspect_plan
            inspect_plan(plan, cancel=cancel)
            preview = png_bytes(render_preview(plan, cancel=cancel))
            cad = png_bytes(render_preview(plan, cancel=cancel, style="cad"))
            progress(100, "Mẫu đã sẵn sàng")
            return art, plan, current_layers, original, preview, cad

        task = Task(token, work)
        task.signals.prepared.connect(self.source_prepared)
        task.signals.done.connect(self.build_done)
        task.signals.error.connect(self.work_error)
        task.signals.cancelled.connect(self.work_cancelled)
        self.start_task(task)

    def start_task(self, task):
        self.tasks[task.token] = task
        task.signals.progress.connect(self.work_progress)
        task.signals.finished.connect(self.task_finished)
        self.pool.start(task)

    def task_finished(self, token):
        self.tasks.pop(token, None)
        if token == self.token and self.cancel_event.is_set() and self.cancel_button.isVisible():
            self.work_cancelled(token)

    def update_artwork_controls(self, original):
        artwork = self.artwork
        self.source_title.setText(artwork.source_name)
        self.source_state.setText("Thay đổi chưa lưu" if self.dirty else "Dự án đã lưu" if self.project_path else "Chưa lưu dự án")
        if artwork.vector_info.get('kind')=='generated-lettering':
            self.source_meta.setText(f"Chữ thêu · {len(artwork.design_info.get('lettering',[]))} nhóm\n{len(artwork.regions)} vùng · nền vector")
        elif artwork.vector_info.get("direct_geometry"):
            info = artwork.vector_info
            kind = "PDF" if info["kind"] == "imported-pdf" else "SVG"
            page = f" · trang {info['source_page']}/{info['page_count']}" if kind == "PDF" else ""
            self.source_meta.setText(f"{kind} vector{page} · {len(artwork.regions)} vùng\n"
                                     f"Gốc: {info['width_mm']:g} × {info['height_mm']:g} mm")
        else:
            self.source_meta.setText(f"{artwork.original_size[0]} × {artwork.original_size[1]} px\n"
                                     f"Vùng hình: {artwork.image.width} × {artwork.image.height} px")
        self.source_thumbnail.setPixmap(original.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.update_dimensions()

    def source_prepared(self, token, result):
        if token != self.token or self.cancel_event.is_set():
            return
        self.artwork, settings, self.layers, image_bytes = result
        self.pending_source, self.resegment = None, False
        self.plan = None
        self.reset_playback()
        self.apply_settings(settings)
        original = QPixmap()
        original.loadFromData(image_bytes, "PNG")
        self.canvas.set_source(original)
        self.update_artwork_controls(original)
        self.populate_layers()
        self.editor_document(reset=True)
        for metric in self.metrics:
            metric.setText("—")

    def build_done(self, token, result):
        if token != self.token or self.cancel_event.is_set():
            return
        artwork, plan, layers, original_bytes, preview_bytes, cad_bytes = result
        self.artwork, self.plan, self.layers = artwork, plan, layers
        from .plan_cache import command_signature
        self._last_plan=plan;self._last_plan_signature=command_signature(artwork,plan.settings,layers)
        self.apply_settings(plan.settings)
        self.pending_source, self.resegment = None, False
        original, preview, cad = QPixmap(), QPixmap(), QPixmap()
        original.loadFromData(original_bytes, "PNG")
        preview.loadFromData(preview_bytes, "PNG")
        cad.loadFromData(cad_bytes, "PNG")
        self.canvas.set_plan(plan, original, preview, cad)
        self.editor_document()
        self.reset_playback()
        self.update_artwork_controls(original)
        self.populate_layers()
        bounds = plan.bounds
        self.metrics[0].setText(f"{bounds[2]-bounds[0]:.1f} × {bounds[3]-bounds[1]:.1f} mm")
        self.metrics[1].setText(f"{plan.stitch_count:,}".replace(",", "."))
        self.metrics[2].setText(str(plan.color_changes))
        self.layer_count.setText(f"{len(plan.layers)} màu")
        self.export_button.setEnabled(not any(issue.severity == "error" for issue in plan.preflight))
        self.save_button.setEnabled(True)
        self.cancel_button.setVisible(False)
        self.progress.setValue(100)
        self.progress.hide()
        engine_name = {"zigzag": "ZigZag", "inkstitch": "Ink/Stitch", "native": "Tatami"}[plan.settings.engine]
        self.work_label.setText(f"Sẵn sàng xuất · {engine_name} · Ngoại tuyến")
        diagnostic = [issue for issue in plan.preflight if issue.severity in ("error", "warning")]
        messages = list(plan.warnings)
        if diagnostic:
            messages.append(f"Kiểm tra trước xuất: {len(diagnostic)} mục cần xem. Mở nút Kiểm tra trong bảng chỉ.")
        self.set_message(" · ".join(messages), "notice", visible=bool(messages))

    def work_progress(self, token, value, message):
        if token == self.token:
            self.progress.setValue(value)
            self.progress.setVisible(value < 100)
            self.work_label.setText(message)

    def work_error(self, token, error):
        if token != self.token:
            return
        was_exporting = self.exporting
        self.exporting = False
        self.set_controls(True)
        self.canvas.pending = False
        self.canvas.update()
        self.cancel_button.setVisible(False)
        self.progress.setValue(0)
        self.progress.hide()
        self.work_label.setText("Cần điều chỉnh mẫu")
        self.set_message(error, "error")
        self.export_button.setEnabled(was_exporting and self.plan is not None)
        self.save_button.setEnabled(self.artwork is not None and self.pending_source is None)
        self.editor_document()

    def work_cancelled(self, token):
        if token != self.token:
            return
        was_exporting = self.exporting
        self.exporting = False
        self.set_controls(True)
        self.canvas.pending = False
        self.canvas.update()
        self.cancel_button.setVisible(False)
        self.cancel_button.setEnabled(True)
        self.save_button.setEnabled(self.artwork is not None and self.pending_source is None)
        self.editor_document()
        self.export_button.setEnabled(was_exporting and self.plan is not None)
        self.work_label.setText("Đã hủy xử lý")
        self.set_message("Đã hủy. Thay đổi thiết lập hoặc mở ảnh để tạo lại mẫu.")
        self.progress.setValue(0)
        self.progress.hide()

    def cancel_work(self):
        self.timer.stop()
        self.cancel_event.set()
        if self.token in self.tasks:
            self.work_label.setText("Đang hủy xử lý…")
            self.cancel_button.setEnabled(False)
        else:
            self.work_cancelled(self.token)

    def populate_layers(self, selected_id=None):
        current = self.selected_layer()
        selected_id = selected_id or (current.id if current else None)
        current_item = self.tree.currentItem()
        selected_region = current_item.data(0, Qt.ItemDataRole.UserRole+1) if current_item else None
        expanded = {self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                    for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).isExpanded()}
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for order, layer in enumerate(self.layers, 1):
                stitches = self.plan.layer_stitches(layer.id) if self.plan else 0
                parent = QTreeWidgetItem([f"{order:02d}  {layer.name}", f"{stitches:,}".replace(",", ".")])
                parent.setData(0, Qt.ItemDataRole.UserRole, layer.id)
                parent.setIcon(0, swatch(layer.color))
                parent.setCheckState(0, Qt.CheckState.Checked if layer.enabled else Qt.CheckState.Unchecked)
                parent.setToolTip(0, f"{layer.name} · {layer.color}\nMã chỉ: {layer.code or 'chưa đặt'}")
                self.tree.addTopLevelItem(parent)
                parent.setExpanded(layer.id in expanded)
                selected_child = None
                regions = [region for region in self.artwork.regions if region.layer_id == layer.id]
                for index, region in enumerate(regions, 1):
                    child = QTreeWidgetItem([f"Vùng {index:02d}", ""])
                    child.setData(0, Qt.ItemDataRole.UserRole, layer.id)
                    child.setData(0, Qt.ItemDataRole.UserRole+1, region.id)
                    mode = {"inherit": "Theo toàn mẫu", "auto": "Tự động", "tatami": "Tatami", "satin": "Satin", "run": "Run"}[region.stitch_type]
                    child.setToolTip(0, f"{mode}\n{region.id}")
                    parent.addChild(child)
                    if region.id == selected_region:
                        selected_child = child
                if layer.id == selected_id:
                    self.tree.setCurrentItem(selected_child or parent)
            if self.tree.currentItem() is None and self.tree.topLevelItemCount():
                self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.selection_changed()

    def selected_layer(self):
        item = self.tree.currentItem()
        layer_id = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        return next((layer for layer in self.layers if layer.id == layer_id), None)

    def selected_region(self):
        item = self.tree.currentItem()
        region_id = item.data(0, Qt.ItemDataRole.UserRole+1) if item else None
        return next((region for region in self.artwork.regions if region.id == region_id), None) if self.artwork else None

    def selection_changed(self, *_):
        layer = self.selected_layer()
        self.layer_editor.setEnabled(layer is not None)
        self.up_button.setEnabled(layer is not None and self.layers.index(layer) > 0)
        self.down_button.setEnabled(layer is not None and self.layers.index(layer) < len(self.layers)-1)
        region = self.selected_region()
        self.region_editor.setVisible(region is not None)
        if region is not None:
            item = self.tree.currentItem()
            title = f"Mũi riêng · {item.text(0)}"
            self.region_title.setText(title)
            self.region_mode_combo.setAccessibleName(title)
            with QSignalBlocker(self.region_mode_combo):
                self.region_mode_combo.setCurrentIndex(self.region_mode_combo.findData(region.stitch_type))
            inherited = (layer.angle_deg if layer and layer.angle_deg is not None else self.angle_spin.value())
            with QSignalBlocker(self.region_custom_angle):
                self.region_custom_angle.setChecked(region.angle_deg is not None)
            with QSignalBlocker(self.region_angle):
                self.region_angle.setValue(region.angle_deg if region.angle_deg is not None else inherited)
            self.region_angle.setVisible(region.angle_deg is not None)
            self.region_inherited_angle.setVisible(region.angle_deg is None)
            self.region_inherited_angle.setText(f"Theo lớp / mẫu · {inherited:g}°")
            blend=any(region.id in g.get('region_ids',[]) for g in self.artwork.design_info.get('blend_groups',[]))
            self.region_mode_combo.setEnabled(not blend)
            self.region_custom_angle.setVisible(not blend)
            if blend:
                self.region_angle.hide();self.region_inherited_angle.hide()
                self.region_hint.setText('Hiệu ứng phối hai màu dùng các hàng kim đã tính. Bấm Thuộc tính để chỉnh mật độ, góc và lót; khôi phục vùng gốc trước khi sửa biên.')
            elif region.satin_paths:
                self.region_hint.setText('Cột chữ gốc giữ các đường thêu của font. Sửa nội dung từ Năng suất → Chữ thêu. Đổi loại mũi sẽ chuyển sang mảng gần đúng; kiểm tra lại hình và đường kim.')
            else:self.region_hint.setText('Góc vùng ưu tiên hơn góc lớp và góc toàn mẫu. Tatami theo góc hàng; Satin đi giữa hai biên cột. Lót và nối có thể khác hướng lớp phủ.')
            if hasattr(self,'properties_button'):self.properties_button.setText('Thuộc tính phối màu…' if blend else 'Thuộc tính vùng…')
            # Showing the editor shrinks the tree after this signal returns.
            QTimer.singleShot(0, self.ensure_current_region_visible)
        if layer:
            for widget, value in ((self.thread_name, layer.name), (self.thread_code, layer.code)):
                with QSignalBlocker(widget):
                    widget.setText(value)
            self.color_button.setIcon(swatch(layer.color))
            self.color_button.setText(f"  {layer.color.upper()} · Đổi màu")
            with QSignalBlocker(self.custom_angle):
                self.custom_angle.setChecked(layer.angle_deg is not None)
            with QSignalBlocker(self.layer_angle):
                self.layer_angle.setValue(layer.angle_deg if layer.angle_deg is not None else self.angle_spin.value())
            self.layer_angle.setEnabled(layer.angle_deg is not None)
            self.layer_angle.setVisible(layer.angle_deg is not None)
            self.inherited_angle.setVisible(layer.angle_deg is None)
            self.inherited_angle.setText(f"Theo mẫu · {self.angle_spin.value():g}°")
            self.selected_thread_title.setText(f"Chỉnh chỉ · {layer.name}")
            item = self.tree.currentItem()
            self.split_button.setEnabled(bool(item.data(0, Qt.ItemDataRole.UserRole+1)) and len(self.layers) < 16)
            self.split_button.setVisible(bool(item.data(0, Qt.ItemDataRole.UserRole+1)))
        self.editor_selection_changed()

    def ensure_current_region_visible(self):
        item = self.tree.currentItem()
        if item is not None:
            self.tree.scrollToItem(item)

    def layer_checked(self, item, column):
        if item.parent() is not None:
            return
        layer = next((layer for layer in self.layers if layer.id == item.data(0, Qt.ItemDataRole.UserRole)), None)
        if layer:
            layer.enabled = item.checkState(0) == Qt.CheckState.Checked
            self.changed()

    def edit_region_type(self, *_):
        region = self.selected_region()
        mode = self.region_mode_combo.currentData()
        if region is None or self.exporting or mode == region.stitch_type:
            return
        if any(region.id in g.get('region_ids',[]) for g in self.artwork.design_info.get('blend_groups',[])):
            with QSignalBlocker(self.region_mode_combo):self.region_mode_combo.setCurrentIndex(self.region_mode_combo.findData(region.stitch_type))
            self.set_message('Chỉnh hiệu ứng bằng Thuộc tính phối màu; khôi phục vùng gốc để đổi loại mũi.','notice');return
        # Never mutate geometry/settings held by an in-flight worker or the previous plan.
        self.artwork = replace(self.artwork, regions=[replace(item, stitch_type=mode,
            satin_paths=item.satin_paths if mode=='satin' else None,font_underlay=item.font_underlay if mode=='satin' else {},
            style=replace(item.style,underlay_mode='inherit') if item.style.underlay_mode=='font' and mode!='satin' else item.style) if item.id == region.id else item
                                                     for item in self.artwork.regions])
        self.changed()

    def pick_color(self):
        layer = self.selected_layer()
        if layer is None or self.exporting:
            return
        color = QColorDialog.getColor(QColor(layer.color), self, "Chọn màu cuộn chỉ")
        if color.isValid():
            layer.color = color.name()
            self.selection_changed()
            self.changed()

    def edit_region_angle(self, *_):
        region = self.selected_region()
        if region is None or self.exporting:
            return
        angle = self.region_angle.value() if self.region_custom_angle.isChecked() else None
        if angle == region.angle_deg:
            return
        self.artwork = replace(self.artwork, regions=[replace(item, angle_deg=angle) if item.id == region.id else item
                                                     for item in self.artwork.regions])
        self.region_angle.setVisible(angle is not None)
        self.region_inherited_angle.setVisible(angle is None)
        self.changed()

    def edit_thread(self):
        layer = self.selected_layer()
        if layer:
            name, code = self.thread_name.text().strip() or layer.name, self.thread_code.text().strip()
            if (name, code) != (layer.name, layer.code):
                layer.name, layer.code = name, code
                self.changed()

    def edit_angle(self, *_):
        layer = self.selected_layer()
        if layer:
            layer.angle_deg = self.layer_angle.value() if self.custom_angle.isChecked() else None
            self.layer_angle.setEnabled(self.custom_angle.isChecked())
            self.layer_angle.setVisible(self.custom_angle.isChecked())
            self.inherited_angle.setVisible(not self.custom_angle.isChecked())
            self.changed()

    def move_layer(self, direction):
        layer = self.selected_layer()
        if layer and not self.exporting:
            index = self.layers.index(layer)
            target = index + direction
            if 0 <= target < len(self.layers):
                self.layers[index], self.layers[target] = self.layers[target], self.layers[index]
                self.populate_layers(layer.id)
                self.changed()

    def split_region(self):
        layer = self.selected_layer()
        item = self.tree.currentItem()
        region_id = item.data(0, Qt.ItemDataRole.UserRole+1) if item else None
        if layer is None or not region_id or len(self.layers) >= 16:
            return
        new_layer = replace(layer, id="region-"+uuid4().hex[:12], name=layer.name+" · riêng")
        self.layers.insert(self.layers.index(layer)+1, new_layer)
        # Copy the region list so any running worker retains an immutable snapshot.
        self.artwork = replace(self.artwork, regions=[replace(region, layer_id=new_layer.id) if region.id == region_id else region
                                                     for region in self.artwork.regions])
        self.populate_layers(new_layer.id)
        self.changed()

    def set_mode(self, mode):
        if mode == "original":
            self.pause_playback()
        self.canvas.mode = mode
        for name, control in self.view_buttons.items():
            control.setChecked(name == mode)
        for name, action in getattr(self, "view_actions", {}).items():
            action.setChecked(name == mode)
        self.canvas.update()

    def toggle_jumps(self, checked):
        self.canvas.show_jumps = checked
        self.canvas.update()

    def reset_playback(self):
        self.pause_playback()
        total = self.plan.stitch_count if self.plan else 0
        with QSignalBlocker(self.playback_slider):
            self.playback_slider.setRange(0, total)
            self.playback_slider.setValue(total)
        self.play_button.setEnabled(bool(total))
        self.playback_slider.setEnabled(bool(total))
        self.update_playback_count(total)

    def update_playback_count(self, position):
        total = self.playback_slider.maximum()
        self.playback_count.setText(f"{position:,} / {total:,} mũi".replace(",", "."))

    def pause_playback(self):
        self.playback_timer.stop()
        self.play_button.setText("Phát mũi")

    def toggle_playback(self):
        if self.plan is None or self.canvas.pending or self.exporting:
            return
        if self.playback_timer.isActive():
            self.pause_playback()
            return
        if self.canvas.mode == "original":
            self.set_mode("stitches")
        if self.playback_slider.value() >= self.playback_slider.maximum():
            self.playback_slider.setValue(0)
        self.play_button.setText("Tạm dừng")
        self.playback_timer.start()

    def seek_playback(self, position):
        self.canvas.set_playback_position(position)
        self.update_playback_count(position)

    def advance_playback(self):
        total = self.playback_slider.maximum()
        value = min(total, self.playback_slider.value()+max(1, min(1000, total//250)))
        self.playback_slider.setValue(value)
        if value >= total:
            self.pause_playback()

    def choose_png(self):
        path, _ = QFileDialog.getOpenFileName(self, "Mở ảnh hoặc vector", "", "Ảnh và vector (*.png *.jpg *.jpeg *.webp *.svg *.pdf);;Vector SVG/PDF (*.svg *.pdf);;Ảnh PNG/JPG/WebP (*.png *.jpg *.jpeg *.webp)")
        if path:
            self.open_source(Path(path))

    def choose_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Mở dự án", "", "Dự án DTEmb (*.muitheu)")
        if path:
            self.open_source(Path(path))

    def open_vector_dialog(self):
        if self.exporting:
            return
        from .vector_ui import VectorDialog
        dialog = VectorDialog(self.artwork, width_mm=self.width_spin.value(), parent=self,
                              apply_validator=self.may_discard)
        dialog.exec()
        if dialog.use_result and dialog.result is not None:
            self.apply_vector_result(dialog.result)
        dialog.deleteLater()

    def apply_vector_result(self, result):
        """Only called after the user explicitly chooses Dùng cho mẫu thêu."""
        self.cancel_event.set()
        self.timer.stop()
        self.artwork = deepcopy(result.artwork)
        self.layers = deepcopy(self.artwork.layers)
        self.plan = None
        self.pending_source = None
        self.resegment = False
        self.project_path = None
        self.dirty = True
        settings = replace(self.settings(), width_mm=result.settings.width_mm, colors=len(self.layers))
        self.apply_settings(settings)
        original = QPixmap()
        original.loadFromData(png_bytes(self.artwork.image), "PNG")
        self.canvas.set_source(original)
        self.canvas.fit()
        self.update_artwork_controls(original)
        self.populate_layers()
        self.editor_document(reset=True)
        self.schedule()

    def may_discard(self):
        if not self.dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Lưu mẫu đang làm?")
        box.setText("Mẫu đang có thay đổi chưa lưu.")
        save = box.addButton("Lưu dự án", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Bỏ thay đổi", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Tiếp tục chỉnh sửa", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is save:
            return self.save()
        return box.clickedButton() is discard

    def open_source(self, path, *, pdf_page=None):
        if self.exporting or not self.may_discard():
            return
        path = Path(path)
        if path.suffix.lower() == ".pdf" and pdf_page is None:
            try:
                from .pdf_import import page_count
                count = page_count(path)
                if count > 1:
                    selected, accepted = QInputDialog.getInt(self, "Chọn trang PDF", f"Nhập mảng vector từ trang (1–{count}):", 1, 1, count)
                    if not accepted:
                        return
                    pdf_page = selected-1
            except DigitizeError:
                pass  # The background importer reports it in the normal retryable flow.
        self.pending_pdf_page = pdf_page if pdf_page is not None else 0
        self.project_path = path if path.suffix.lower() == ".muitheu" else None
        self.pending_source, self.pending_name = path, path.stem
        self.dirty = False
        self.canvas.fit()
        self.schedule()

    def open_demo(self, *_):
        if self.exporting or not self.may_discard():
            return
        is_holes = self.sample_combo.currentIndex() == 1
        self.pending_source = holes() if is_holes else badge()
        self.pending_name = "Chữ O · lỗ rỗng và chỉ trắng" if is_holes else "Huy hiệu Saigon FC"
        with QSignalBlocker(self.colors_spin):
            self.colors_spin.setValue(2 if is_holes else 4)
        self.project_path = None
        self.dirty = False
        self.canvas.fit()
        self.schedule()

    def save(self, checked=False, *, save_as=False):
        if self.artwork is None or not self.save_button.isEnabled():
            return False
        path = self.project_path
        if path is None or save_as:
            filename, _ = QFileDialog.getSaveFileName(self, "Lưu dự án", self.artwork.source_name+".muitheu", "Dự án DTEmb (*.muitheu)")
            if not filename:
                return False
            path = Path(filename)
            if path.suffix.lower() != ".muitheu":
                path = path.with_suffix(".muitheu")
        try:
            save_project(path, self.artwork, self.settings(), self.layers)
            self.project_path, self.dirty = path, False
            self.source_state.setText("Dự án đã lưu")
            self.work_label.setText("Đã lưu dự án")
            return True
        except Exception as exc:
            QMessageBox.warning(self, "Chưa lưu được", str(exc))
            return False

    def set_controls(self, enabled):
        for widget in (self.form_container, self.layer_panel, self.open_button, self.vector_button, self.open_project_button, self.sample_combo):
            widget.setEnabled(enabled)
        self.save_button.setEnabled(enabled and self.artwork is not None and self.pending_source is None)
        self.editor_bar.setEnabled(enabled)
        if self.properties_dialog:
            self.properties_dialog.setEnabled(enabled)
        self.undo_action.setEnabled(enabled and self.undo_stack.canUndo())
        self.redo_action.setEnabled(enabled and self.undo_stack.canRedo())
        for action in getattr(self,'product_actions',[]):action.setEnabled(enabled)
        self.update_engine_controls()
        self.play_button.setEnabled(enabled and self.plan is not None and not self.canvas.pending)
        self.playback_slider.setEnabled(enabled and self.plan is not None and not self.canvas.pending)

    def export_dialog(self):
        if self.plan is None or not self.export_button.isEnabled():
            return
        dialog = ExportDialog(self.plan, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        directory = Path(dialog.path.text().strip())
        formats = dialog.formats()
        destination=bundle_directory(directory,output_stem(self.plan))
        collisions = [name for name in bundle_names(output_stem(self.plan), formats) if (destination/name).exists()]
        overwrite = False
        if collisions:
            response = QMessageBox.question(self, "Xác nhận ghi đè", "Các file sau đã tồn tại:\n"+"\n".join(collisions)+"\n\nGhi đè bộ file này?",
                                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if response != QMessageBox.StandardButton.Yes:
                return
            overwrite = True
        self.token += 1
        self.cancel_event = Event()
        cancel = self.cancel_event
        self.exporting = True
        self.pause_playback()
        self.export_button.setEnabled(False)
        self.set_controls(False)
        self.cancel_button.setVisible(True)
        self.cancel_button.setEnabled(True)
        plan = self.plan
        task = Task(self.token, lambda progress: export_bundle(plan, directory, formats=formats,
                                                              overwrite=overwrite, cancel=cancel, progress=progress))
        task.signals.done.connect(self.export_done)
        task.signals.error.connect(self.work_error)
        task.signals.cancelled.connect(self.work_cancelled)
        self.start_task(task)

    def export_done(self, token, files):
        if token != self.token:
            return
        self.exporting = False
        self.set_controls(True)
        self.export_button.setEnabled(True)
        self.cancel_button.setVisible(False)
        self.work_label.setText(f"Đã xuất {len(files)} file")
        self.set_message("Đã xuất: "+str(files[0].parent))
        box = QMessageBox(self)
        box.setWindowTitle("Đã xuất bộ file")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText("\n".join(path.name for path in files))
        open_folder = box.addButton("Mở thư mục", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Xong", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(files[0].parent)))

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if not self.exporting and urls and urls[0].isLocalFile() and Path(urls[0].toLocalFile()).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".pdf", ".muitheu"):
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            self.open_source(Path(urls[0].toLocalFile()))

    def help(self):
        QMessageBox.information(self, "Cách dùng "+APP_TITLE,
            "1. Mở PNG/JPG/WebP hoặc SVG/PDF vector đã chuyển chữ thành đường nét.\n"
            "2. Đặt chiều rộng mm và chọn khung vừa mẫu.\n"
            "3. Ink/Stitch là bộ tạo mũi mặc định. Có thể chọn Tatami gốc hoặc ZigZag.\n"
            "4. Chỉnh số màu, góc, khoảng hàng và thứ tự lớp; Phát mũi để xem đường kim thật.\n"
            "5. Xuất file máy cùng PDF sản xuất, PNG mô phỏng và bảng chỉ vào một thư mục con mới.\n\n"
            "Ctrl + nhấp trên hình để chọn vùng hoặc cả nhóm chữ; kéo vùng đã chọn để dịch.\n"
            "Space + kéo hoặc chuột giữa để di chuyển khung; phím mũi tên dịch vùng 0,1 mm, Shift dịch 1 mm.\n"
            "Mở lớp để chọn vùng, đặt loại mũi và góc riêng, hoặc tách thành lớp riêng.\n"
            "Thanh công cụ trên hình: Chọn/di chuyển, sửa nút cong, cắt, tạo/lấp lỗ, vẽ cột Satin và điểm vào/ra.\n"
            "Vùng → Thuộc tính để chỉnh mật độ, lót, bù hai phía và chồng mép; có cách nhập tọa độ bằng số.\n"
            "Ctrl+Z hoàn tác, Ctrl+Y làm lại. Lịch sử giữ trong phiên; mở ảnh/tách màu lại sẽ đặt lại lịch sử.\n"
            "Kiểm tra trước xuất cho chọn cảnh báo để đến vùng trên CAD; Sửa vùng mở thông số. Bỏ đánh dấu hoặc Esc để thoát vòng đánh dấu.\n"
            "Góc vùng ưu tiên hơn góc lớp và góc chung; Satin đi ngang theo hai cạnh cột.\n"
            "Tự động ưu tiên Tatami, chỉ chọn Satin cho dải hẹp đơn giản. Run chạy theo đường biên.\n"
            "Màu tối đa là giới hạn; app gộp các sắc độ gần nhau, giữ màu tối và màu nhấn.\n"
            "Đổi số màu hoặc Tách lại màu sẽ đặt lại các sửa đổi bảng chỉ và vùng.\n"
            "SVG/PDF giữ màu và kích thước vùng nhìn thấy, không tách màu lại. PDF nhiều trang cho chọn trang.\n"
            "PDF ảnh scan, chữ chưa chuyển nét, hiệu ứng, màu trong suốt chưa được hỗ trợ.\n"
            "Đường nối gọn và mũi lót có thể khác góc lớp phủ; bật cắt chỉ cho bước nhảy dài.\n"
            "Sau lỗi, sửa thông số để tự tính lại hoặc bấm Tính lại.\n"
            "Sợi nổi mô phỏng ánh sáng trên đường mũi; CAD hiển thị nét kim mảnh.\n\n"
            f"Bản {__version__}: gợi ý vải là điểm bắt đầu, chưa được nghiệm thu bằng thêu thử. "
            "Cần mở file trong phần mềm của xưởng và thêu thử để kiểm tra chất lượng thực tế.\n\n"
            "Tạo mảng màu là công cụ tùy chọn; có thể mở ảnh và tạo mũi trực tiếp.\n"
            "Phím tắt: Ctrl+O mở ảnh · Ctrl+S lưu · Ctrl+E xuất · 0 vừa khung.\n"
            "Alt+1/2/3/4 đổi chế độ xem · Ctrl+Shift+F ẩn/hiện bảng công cụ.\n"
            "Xử lý trên máy, không gửi hình ảnh lên mạng.")

    def closeEvent(self, event):
        if self.exporting:
            QMessageBox.information(self, "Đang xuất file", "Hãy chờ xuất xong hoặc bấm Hủy trước khi đóng.")
            event.ignore()
            return
        if not self.may_discard():
            if hasattr(self,'updates'):self.updates.restart=False
            event.ignore()
            return
        self.pause_playback()
        self.timer.stop()
        self.cancel_event.set()
        self.pool.waitForDone(3000)
        if self.pool.activeThreadCount():
            self.work_label.setText("Đang dừng xử lý…")
            event.ignore()
            QTimer.singleShot(300, self.close)
            return
        if hasattr(self,'updates'):
            try:self.updates.on_close()
            except Exception:logging.exception('Could not start staged update; app remains usable')
        event.accept()


def run(source: Path | None = None, *, smoke_directory: Path | None = None):
    log_override=os.environ.get('DTEMB_LOG_DIR') or os.environ.get('MUITHEU_LOG_DIR')
    log_path = Path(log_override) if log_override else Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME
    log_path.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=log_path / "app.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(APP_NAME)
    configure_app(app)
    window = MainWindow(source)
    screen = app.primaryScreen().availableGeometry()
    window.resize(min(1440, screen.width()-60), min(920, screen.height()-60))
    if smoke_directory is not None:
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.show()
    if smoke_directory is not None:
        # Used by the release check to exercise the actual packaged Qt runtime.
        import json
        import time
        started = time.monotonic()
        smoke_timer = QTimer(window)
        smoke_timer.setInterval(150)

        def smoke_check():
            if window.export_button.isEnabled():
                smoke_timer.stop()
                try:
                    smoke_directory.mkdir(parents=True, exist_ok=True)
                    app.processEvents()
                    window.grab().save(str(smoke_directory / "packaged-ui.png"))
                    formats = ("dst", "pes", "exp", "jef", "vp3")
                    files = export_bundle(window.plan, smoke_directory, formats=formats, overwrite=True)
                    save_project(smoke_directory / "sample.muitheu", window.artwork, window.settings(), window.layers)
                    position = max(1, window.plan.stitch_count//2)
                    window.playback_slider.setValue(position)
                    needles = [c for c in window.plan.commands if c.kind == "stitch"]
                    assert window.canvas.playback_position == position
                    assert window.canvas.playback_point.x() == needles[position-1].x
                    assert window.canvas.playback_point.y() == needles[position-1].y
                    app.processEvents()
                    window.grab().save(str(smoke_directory / "packaged-playback.png"))
                    productivity_checks={
                        'lettering_groups':len(window.artwork.design_info.get('lettering',[])),
                        'colorways':len(window.artwork.design_info.get('colorways',[])),
                        'blend_groups':len(window.artwork.design_info.get('blend_groups',[]))}
                    if productivity_checks['lettering_groups']:
                        from .productivity import BatchRequest,run_batch
                        block=window.artwork.design_info['lettering'][0]
                        request=BatchRequest(smoke_directory/'batch',window.settings(),
                            replace(window.artwork,layers=window.layers),formats=('dst','pes'),
                            naming='name_{row}',csv_rows=[{'name':'AN'},{'name':'MI'}],
                            text_templates={block['id']:'{name}'},overwrite=True)
                        batch=run_batch(request)
                        assert len(batch['jobs'])==2 and all(row['status']=='ok' for row in batch['jobs'])
                        productivity_checks['batch_jobs_checked']=2
                    (smoke_directory / "smoke.json").write_text(json.dumps({
                        "ready": True, "frozen": bool(getattr(sys, "frozen", False)),
                        "version": __version__, "engine": window.plan.engine_info,
                        "playback_position": position, "playback_matches_commands": True,
                        "stitches": window.plan.stitch_count, "color_changes": window.plan.color_changes,
                        "files": [str(path) for path in files],
                        'productivity':productivity_checks,
                    }, ensure_ascii=False, indent=2), encoding="utf-8")
                    app.exit(0)
                except Exception:
                    logging.exception("Packaged smoke test failed")
                    app.exit(2)
            elif time.monotonic() - started > 210:
                smoke_timer.stop()
                logging.error("Smoke timeout: %s", window.message.text())
                app.exit(3)
        smoke_timer.timeout.connect(smoke_check)
        smoke_timer.start()
    return app.exec()
