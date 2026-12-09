"""Productivity dialogs: real stitch lettering, colorways and batch output."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict,replace
from pathlib import Path
from threading import Event

from PIL import Image
from PySide6.QtCore import Qt,QSignalBlocker,QThreadPool,QTimer
from PySide6.QtGui import QColor,QPixmap
from PySide6.QtWidgets import (QCheckBox,QColorDialog,QDialog,QDialogButtonBox,QFileDialog,QFormLayout,
    QHBoxLayout,QHeaderView,QLabel,QLineEdit,QMessageBox,QPlainTextEdit,QScrollArea,QSplitter,
    QTableWidget,QTableWidgetItem,QTabWidget,QVBoxLayout,QWidget,QListWidget)

from .lettering import TextSpec,catalog,metadata
from .models import DigitizeError
from .export import FORMATS
from .preview import render_preview,png_bytes,preview_bounds
from .placement import LetteringPreview
from .productivity import (apply_lettering,apply_colorway,save_colorway,text_spec,blank_artwork,
                          ExportProfile,BatchRequest,read_names_csv,load_profiles,save_profiles)
from .theme import swatch
from .widgets import FocusedComboBox,button,label,number,vertical_field


def detail_image(image):
    return image.crop(detail_crop(image))


def detail_crop(image):
    bounds=image.getbbox()
    if not bounds:return (0,0,image.width,image.height)
    x0,y0,x1,y1=bounds;pad=24
    return (max(0,x0-pad),max(0,y0-pad),min(image.width,x1+pad),min(image.height,y1+pad))


class PreviewDialog(QDialog):
    """One cancellable preview worker; results never overwrite newer edits."""
    def __init__(self,parent=None):
        super().__init__(parent);self.preview_token=0;self.preview_cancel=Event();self.preview_tasks={}
        self.preview_timer=QTimer(self);self.preview_timer.setSingleShot(True);self.preview_timer.setInterval(350)
        self.preview_timer.timeout.connect(self.render_draft)
        self.finished.connect(self.stop_preview)

    def stop_preview(self,*_):self.preview_timer.stop();self.preview_cancel.set();self.preview_token+=1

    def queue_preview(self,*_):
        self.preview_cancel.set();self.preview_token+=1;self.preview_timer.start()

    def start_preview(self,work):
        from .ui import Task
        self.preview_cancel.set();self.preview_cancel=Event();self.preview_token+=1
        token=self.preview_token;task=Task(token,work(self.preview_cancel));self.preview_tasks[token]=task
        task.signals.done.connect(self.preview_ready);task.signals.error.connect(self.preview_failed)
        task.signals.finished.connect(self.preview_finished);QThreadPool.globalInstance().start(task)

    def preview_finished(self,token):self.preview_tasks.pop(token,None)
    def preview_failed(self,token,message):
        if token==self.preview_token:self.status.setText(message);self.status.setObjectName('notice')
    def preview_ready(self,token,result):
        if token!=self.preview_token:return
        data,message=result;pixmap=QPixmap();pixmap.loadFromData(data,'PNG');self.preview_image=pixmap
        if hasattr(self.preview_label,'set_preview'):self.preview_label.set_preview(pixmap)
        else:self.preview_label.setPixmap(pixmap.scaled(self.preview_label.size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        self.status.setText(message)


class LetteringDialog(PreviewDialog):
    def __init__(self,artwork,settings,group=None,parent=None,*,new_document=False):
        super().__init__(parent);self.setWindowTitle('Chữ thêu');self.resize(970,730);self.setMinimumSize(760,580)
        self.artwork=deepcopy(artwork);self.settings=deepcopy(settings);self.group=group;self.new_document=new_document;self.result_data=None
        spec=text_spec(artwork,settings,group) if group else TextSpec()
        root=QVBoxLayout(self);root.setContentsMargins(20,18,20,18);root.setSpacing(12)
        root.addWidget(label('Chữ được dựng từ cột thêu','heading'))
        split=QSplitter();root.addWidget(split,1)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form_widget=QWidget();form=QFormLayout(form_widget);form.setContentsMargins(4,4,14,4);form.setSpacing(12)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows);form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        scroll.setWidget(form_widget);split.addWidget(scroll)
        self.text=QPlainTextEdit(spec.text);self.text.setAccessibleName('Nội dung chữ thêu');self.text.setMaximumHeight(100)
        form.addRow('Nội dung',self.text)
        self.font=FocusedComboBox();self.font.setAccessibleName('Font thêu')
        for key,data in catalog():self.font.addItem(data['name'],key)
        self.font.setCurrentIndex(self.font.findData(spec.font_id));form.addRow('Font thêu',self.font)
        self.font_hint=label('','muted',True);form.addRow(self.font_hint)
        self.size=number(2,100,spec.size_mm,' mm',1,.5);form.addRow('Cỡ font',self.size)
        self.tracking=number(-1,20,spec.tracking_mm,' mm',2,.1);form.addRow('Giãn ký tự',self.tracking)
        self.leading=number(.8,3,spec.line_spacing,' ×',2,.1);form.addRow('Giãn dòng',self.leading)
        self.curve=number(-160,160,spec.curve_deg,'°',0,5);form.addRow('Độ cong dòng',self.curve)
        self.x=number(0,500,spec.x_mm,' mm',1,.5);self.y=number(0,500,spec.y_mm,' mm',1,.5)
        form.addRow('Vị trí X',self.x);form.addRow('Vị trí Y',self.y)
        self.color=spec.color;self.color_button=button('Đổi màu chỉ',self.pick_color);self.color_button.setIcon(swatch(self.color));form.addRow('Màu chữ',self.color_button)
        self.layer=FocusedComboBox();self.layer.addItem('Lớp chỉ mới',None)
        for layer in artwork.layers:self.layer.addItem(layer.name+' · '+layer.color,layer.id)
        if group:
            index=self.layer.findData(group.get('layer_id'));self.layer.setCurrentIndex(max(0,index));self.layer.setEnabled(False)
        form.addRow('Lớp hiện tại' if group else 'Đưa vào lớp',self.layer)
        form.addRow(label('Đổi màu một nhóm đang dùng chung chỉ sẽ thêm lớp chỉ riêng cho nhóm đó.','muted',True))
        self.allow=QCheckBox('Cho phép cỡ ngoài khuyến nghị để thêu thử');self.allow.setChecked(spec.allow_outside_recommendation);form.addRow(self.allow)
        if new_document:
            self.frame_width=number(10,500,settings.width_mm,' mm',0,10)
            self.frame_height=number(10,500,artwork.height_mm(settings.width_mm),' mm',0,10)
            form.addRow('Khổ mẫu rộng',self.frame_width);form.addRow('Khổ mẫu cao',self.frame_height)
            self.frame_width.valueChanged.connect(self.queue_preview);self.frame_height.valueChanged.connect(self.queue_preview)
        preview=QWidget();preview_layout=QVBoxLayout(preview);preview_layout.setContentsMargins(14,0,0,0)
        preview_layout.addWidget(label('Xem đúng đường mũi','section'))
        self.preview_label=LetteringPreview();self.preview_label.setMinimumSize(300,280)
        self.preview_label.translated.connect(self.move_preview)
        self.preview_label.setStyleSheet('background:#fcfbf5;border:1px solid #dce2db;');preview_layout.addWidget(self.preview_label,1)
        self.status=label('','muted',True);preview_layout.addWidget(self.status)
        preview_layout.addWidget(label('Ctrl + nhấp vào chữ để chọn · Kéo để đặt vị trí · Esc bỏ chọn. Phím mũi tên dịch 0,1 mm; Shift dịch 1 mm.','muted',True))
        preview_layout.addWidget(label('Giữ hình cột, hướng kim và các dấu có trong font. App báo ký tự thiếu. Font nhỏ hoặc cỡ ngoài khuyến nghị cần kiểm tra kim, chỉ và thêu thử.','muted',True))
        if group:preview_layout.addWidget(label('Sửa nội dung sẽ dựng lại nhóm chữ này. Các chỉnh nút thủ công trong nhóm được thay thế; Ctrl+Z có thể hoàn tác.','notice',True))
        split.addWidget(preview);split.setSizes([360,550])
        controls=QDialogButtonBox();controls.addButton('Hủy',QDialogButtonBox.ButtonRole.RejectRole)
        self.apply_button=controls.addButton('Tạo chữ' if not group else 'Cập nhật nhóm chữ',QDialogButtonBox.ButtonRole.AcceptRole);self.apply_button.setObjectName('primary')
        controls.rejected.connect(self.reject);controls.accepted.connect(self.apply);root.addWidget(controls)
        self.font.currentIndexChanged.connect(self.font_changed);self.text.textChanged.connect(self.queue_preview)
        for widget in (self.size,self.tracking,self.leading,self.curve,self.x,self.y):widget.valueChanged.connect(self.queue_preview)
        self.allow.toggled.connect(self.queue_preview);self.layer.currentIndexChanged.connect(self.queue_preview)
        self.font_changed(reset_size=False);self.queue_preview()

    def font_changed(self,*_,reset_size=True):
        data=metadata(self.font.currentData());lo=data['size']*data.get('min_scale',1);hi=data['size']*data.get('max_scale',1)
        notes={'glacial_tiny':'Dùng chỉ 60 wt và kim 8/60 cho font Tiny. Mô phỏng sợi của app là minh họa 40 wt.',
               'excalibur_KOR':'Font thêu chữ đứng có nét trang trí. Kiểm tra các dấu có trong nội dung.',
               'montecarlo':'Font chữ viết tay, có nhiều ký tự tiếng Việt. Kiểm tra kích thước và từng dấu.',
               'neon_blinking':'Font mũi chạy cho chữ cỡ lớn. Khác với bề mặt phủ Satin.'}
        self.font_hint.setText(f"Khuyến nghị {lo:g}–{hi:g} mm · {data['font_license']}\n{notes[self.font.currentData()]}")
        if reset_size:self.size.setValue(data['size'])
        self.queue_preview()

    def pick_color(self):
        color=QColorDialog.getColor(QColor(self.color),self,'Màu chỉ chữ')
        if color.isValid():self.color=color.name();self.color_button.setIcon(swatch(self.color));self.queue_preview()

    def spec(self):
        return TextSpec(self.text.toPlainText(),self.font.currentData(),self.size.value(),self.tracking.value(),self.leading.value(),self.curve.value(),self.x.value(),self.y.value(),self.color,self.allow.isChecked())

    def draft(self):
        artwork=self.artwork;settings=self.settings
        if self.new_document:
            artwork=blank_artwork(self.frame_width.value(),self.frame_height.value())
            settings=replace(settings,width_mm=self.frame_width.value(),hoop_width_mm=max(settings.hoop_width_mm,self.frame_width.value()),hoop_height_mm=max(settings.hoop_height_mm,self.frame_height.value()))
        return apply_lettering(artwork,settings,self.spec(),group_id=self.group.get('id') if self.group else None,target_layer_id=self.layer.currentData())

    def render_draft(self):
        try:art,cfg,warnings,group_id=self.draft()
        except Exception as exc:self.status.setText(str(exc));self.apply_button.setEnabled(False);return
        self.apply_button.setEnabled(False);self.status.setText('Đang tạo mũi chữ…')
        def factory(cancel):
            def work(progress):
                from .engines import generate_plan
                plan=generate_plan(art,cfg,layers=art.layers,cancel=cancel)
                image=render_preview(plan,cancel=cancel);crop=detail_crop(image);bounds=preview_bounds(plan)
                group=next(g for g in art.design_info['lettering'] if g['id']==group_id)
                placement=(art,cfg,group['region_ids'],crop,min(13,2200/max(bounds[2]-bounds[0],bounds[3]-bounds[1])),bounds)
                return png_bytes(image.crop(crop)),f"{plan.stitch_count:,} mũi · {plan.bounds[2]-plan.bounds[0]:.1f} × {plan.bounds[3]-plan.bounds[1]:.1f} mm\n"+' · '.join(warnings),placement
            return work
        self.start_preview(factory)

    def queue_preview(self,*_):
        if hasattr(self,'apply_button'):self.apply_button.setEnabled(False)
        if hasattr(self,'preview_label'):self.preview_label.placement=None
        super().queue_preview()

    def preview_ready(self,token,result):
        if token!=self.preview_token:return
        data,message,placement=result
        super().preview_ready(token,(data,message));self.preview_label.set_placement(*placement)
        if token==self.preview_token:self.apply_button.setEnabled(True)

    def move_preview(self,dx,dy):
        with QSignalBlocker(self.x),QSignalBlocker(self.y):
            self.x.setValue(self.x.value()+dx);self.y.setValue(self.y.value()+dy)
        self.queue_preview()

    def apply(self):
        try:self.result_data=self.draft();self.accept()
        except Exception as exc:self.status.setText(str(exc));self.apply_button.setEnabled(False)


class ColorwaysDialog(PreviewDialog):
    def __init__(self,artwork,layers,plan,parent=None):
        super().__init__(parent);self.setWindowTitle('Bảng chỉ & phối màu');self.resize(950,640);self.setMinimumSize(760,520)
        self.artwork=deepcopy(artwork);self.layers=[replace(l) for l in layers];self.plan=plan;self.result_data=None;self.current_way=None
        self.fabric=artwork.design_info.get('fabric_color','#fcfbf5');self.loading=False
        root=QVBoxLayout(self);root.setContentsMargins(20,18,20,18);root.setSpacing(12)
        root.addWidget(label('Một mẫu, nhiều phương án chỉ','heading'))
        top=QHBoxLayout();self.ways=FocusedComboBox();self.ways.setAccessibleName('Phối màu đã lưu');self.refresh_ways();top.addWidget(self.ways,1)
        self.name=QLineEdit('Phương án mới');self.name.setMaxLength(80);self.name.setAccessibleName('Tên phối màu');top.addWidget(self.name,1)
        top.addWidget(button('Lưu phương án',self.save_way));root.addLayout(top)
        split=QSplitter();root.addWidget(split,1)
        self.table=QTableWidget(len(layers),3);self.table.setHorizontalHeaderLabels(['Màu chỉ','Tên chỉ','Mã cuộn'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch);self.table.setMinimumWidth(330)
        for i,layer in enumerate(self.layers):
            control=button(layer.color,lambda checked=False,index=i:self.pick_thread(index));control.setIcon(swatch(layer.color));self.table.setCellWidget(i,0,control)
            self.table.setItem(i,1,QTableWidgetItem(layer.name));self.table.setItem(i,2,QTableWidgetItem(layer.code))
        self.table.itemChanged.connect(self.queue_preview);split.addWidget(self.table)
        preview=QWidget();body=QVBoxLayout(preview)
        self.preview_label=QLabel('');self.preview_label.setMinimumSize(300,280);self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter);body.addWidget(self.preview_label,1)
        self.fabric_button=button('Màu vải mô phỏng',self.pick_fabric);self.fabric_button.setIcon(swatch(self.fabric));body.addWidget(self.fabric_button)
        self.status=label('','muted',True);body.addWidget(self.status);split.addWidget(preview);split.setSizes([450,450])
        root.addWidget(label('Phối màu giữ hình học, góc, thứ tự và tọa độ kim. RGB dùng để đối chiếu; nhập hãng/mã theo cuộn chỉ thật. Màu vải chỉ đổi nền xem trước.','muted',True))
        controls=QDialogButtonBox();controls.addButton('Hủy',QDialogButtonBox.ButtonRole.RejectRole);apply=controls.addButton('Áp dụng bảng chỉ',QDialogButtonBox.ButtonRole.AcceptRole);apply.setObjectName('primary')
        controls.rejected.connect(self.reject);controls.accepted.connect(self.apply);root.addWidget(controls)
        self.ways.currentIndexChanged.connect(self.select_way);self.queue_preview()

    def refresh_ways(self,selected=None):
        with QSignalBlocker(self.ways):
            self.ways.clear();self.ways.addItem('Bảng chỉ hiện tại',None)
            for way in self.artwork.design_info.get('colorways',[]):self.ways.addItem(way['name'],way['id'])
            if selected:self.ways.setCurrentIndex(self.ways.findData(selected))

    def draft_layers(self):
        return [replace(layer,name=self.table.item(i,1).text().strip()[:120] or layer.name,code=self.table.item(i,2).text().strip()[:80]) for i,layer in enumerate(self.layers)]

    def select_way(self,*_):
        way_id=self.ways.currentData();self.current_way=way_id
        if way_id is None:return
        way=next(w for w in self.artwork.design_info.get('colorways',[]) if w['id']==way_id)
        _,self.layers=apply_colorway(self.artwork,self.layers,way);self.fabric=way['fabric_color'];self.name.setText(way['name']);self.fabric_button.setIcon(swatch(self.fabric))
        with QSignalBlocker(self.table):
            for i,layer in enumerate(self.layers):
                self.table.cellWidget(i,0).setText(layer.color);self.table.cellWidget(i,0).setIcon(swatch(layer.color))
                self.table.item(i,1).setText(layer.name);self.table.item(i,2).setText(layer.code)
        self.queue_preview()

    def pick_thread(self,index):
        color=QColorDialog.getColor(QColor(self.layers[index].color),self,'Chọn màu chỉ')
        if color.isValid():
            self.layers[index]=replace(self.layers[index],color=color.name());self.table.cellWidget(index,0).setText(color.name());self.table.cellWidget(index,0).setIcon(swatch(color.name()));self.queue_preview()

    def pick_fabric(self):
        color=QColorDialog.getColor(QColor(self.fabric),self,'Màu vải để đối chiếu')
        if color.isValid():self.fabric=color.name();self.fabric_button.setIcon(swatch(self.fabric));self.queue_preview()

    def save_way(self):
        try:
            self.artwork,way=save_colorway(self.artwork,self.draft_layers(),self.name.text(),self.fabric,way_id=self.current_way)
            self.current_way=way['id'];self.refresh_ways(way['id']);self.status.setText('Đã lưu phương án trong bản nháp; bấm Áp dụng để đưa vào dự án.')
        except DigitizeError as exc:self.status.setText(str(exc))

    def render_draft(self):
        if self.plan is None:self.status.setText('Chờ tạo mũi để xem sợi; vẫn lưu và áp dụng bảng chỉ được.');return
        layers=self.draft_layers();plan=replace(self.plan,layers=layers);fabric=self.fabric
        def factory(cancel):
            def work(progress):
                image=detail_image(render_preview(plan,cancel=cancel));background=Image.new('RGBA',image.size,fabric);background.alpha_composite(image)
                return png_bytes(background),f'{len(layers)} cuộn chỉ · Giữ nguyên {plan.stitch_count:,} mũi'
            return work
        self.start_preview(factory)

    def apply(self):
        layers=self.draft_layers();info=deepcopy(self.artwork.design_info);info['fabric_color']=self.fabric
        self.result_data=replace(self.artwork,layers=layers,design_info=info),layers;self.accept()


class BatchDialog(QDialog):
    def __init__(self,artwork,settings,parent=None):
        super().__init__(parent);self.setWindowTitle('Hồ sơ xưởng & xuất hàng loạt');self.resize(870,720);self.setMinimumSize(690,570)
        self.artwork=artwork;self.settings=settings;self.sources=[];self.csv_rows=[];self.result_data=None
        try:self.profiles=load_profiles()
        except DigitizeError as exc:self.profiles=[ExportProfile()];self.profile_error=str(exc)
        root=QVBoxLayout(self);root.setContentsMargins(20,18,20,18);root.setSpacing(10)
        root.addWidget(label('Chuẩn bị một lượt xuất','heading'))
        profile_row=QHBoxLayout();self.profile=FocusedComboBox();self.profile.addItems([p.name for p in self.profiles]);profile_row.addWidget(self.profile,1)
        self.profile_name=QLineEdit(self.profiles[0].name);self.profile_name.setMaxLength(80);profile_row.addWidget(self.profile_name,1)
        profile_row.addWidget(button('Lưu hồ sơ',self.save_profile));root.addLayout(profile_row)
        self.tabs=QTabWidget();root.addWidget(self.tabs,1)
        source=QWidget();source_body=QVBoxLayout(source)
        self.current=QCheckBox('Dùng mẫu đang mở');self.current.setChecked(artwork is not None);self.current.setEnabled(artwork is not None);source_body.addWidget(self.current)
        source_body.addWidget(label('Bỏ chọn để xuất danh sách file. Dự án giữ engine và thiết lập đã lưu; ảnh/vector dùng thiết lập hiện tại. PDF lấy trang đầu.','muted',True))
        self.files=QListWidget();source_body.addWidget(self.files,1)
        row=QHBoxLayout();row.addWidget(button('Thêm file…',self.add_sources));row.addWidget(button('Bỏ file đang chọn',self.remove_source));row.addStretch();source_body.addLayout(row)
        self.widths=QLineEdit();self.widths.setPlaceholderText('Giữ size gốc, hoặc nhập: 80, 100, 120');self.widths.setAccessibleName('Các kích thước xuất mm')
        source_body.addLayout(vertical_field('Chiều rộng mẫu (mm)',self.widths))
        source_body.addWidget(label('Đổi size thu/phóng toàn bộ mẫu, gồm chữ; đường kim được tính lại cho từng size. Mỗi lượt tối đa 1.000 mẫu.','muted',True))
        self.all_ways=QCheckBox('Xuất mọi phối màu đã lưu trong từng mẫu');source_body.addWidget(self.all_ways)
        self.tabs.addTab(source,'Mẫu & kích thước')
        names=QWidget();names_body=QVBoxLayout(names)
        names_body.addWidget(label('Tên và số áo từ CSV UTF-8','section'))
        names_body.addWidget(label('Dùng mẫu hiện tại có nhóm chữ. Ví dụ tiêu đề name,number; nội dung nhóm {name} hoặc {name} {number}. Font thiếu ký tự sẽ báo lỗi cho đúng dòng.','muted',True))
        self.csv_label=label('Chưa chọn CSV','muted',True);names_body.addWidget(self.csv_label)
        csv_row=QHBoxLayout();csv_row.addWidget(button('Mở CSV…',self.choose_csv));csv_row.addWidget(button('Bỏ CSV',self.clear_csv));csv_row.addStretch();names_body.addLayout(csv_row)
        groups=artwork.design_info.get('lettering',[]) if artwork else []
        self.templates=QTableWidget(len(groups),2);self.templates.setHorizontalHeaderLabels(['Nhóm chữ dùng CSV','Mẫu nội dung'])
        self.templates.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for i,group in enumerate(groups):
            item=QTableWidgetItem(str(group.get('spec',{}).get('text','Nhóm chữ'))[:70]);item.setData(Qt.ItemDataRole.UserRole,group['id']);item.setCheckState(Qt.CheckState.Checked if i==0 else Qt.CheckState.Unchecked)
            self.templates.setItem(i,0,item);self.templates.setItem(i,1,QTableWidgetItem('{name} {number}' if i==0 else '{number}'))
        names_body.addWidget(self.templates,1)
        self.csv_preview=QTableWidget();self.csv_preview.setMaximumHeight(170);names_body.addWidget(self.csv_preview)
        self.tabs.addTab(names,'Danh sách tên')
        output=QWidget();form=QFormLayout(output);form.setContentsMargins(14,16,14,16);form.setSpacing(12)
        formats=QHBoxLayout();self.formats={}
        for fmt in FORMATS:
            check=QCheckBox(fmt.upper());formats.addWidget(check);self.formats[fmt]=check
        form.addRow('Định dạng máy',formats)
        self.path=QLineEdit();path_row=QHBoxLayout();path_row.addWidget(self.path,1);path_row.addWidget(button('Chọn…',self.choose_directory));form.addRow('Thư mục xuất',path_row)
        self.naming=QLineEdit();form.addRow('Mẫu đặt tên file',self.naming)
        form.addRow(label('Các trường: {source}, {width}, {colorway}, {row}, {name}, {number}. Với CSV/phối màu, thêm trường phù hợp để mỗi mẫu có tên riêng.','muted',True))
        self.overwrite=QCheckBox('Cho phép ghi đè bộ file cùng tên đã có trong thư mục');form.addRow(self.overwrite)
        self.continue_errors=QCheckBox('Tiếp tục mẫu còn lại nếu một mẫu lỗi');self.continue_errors.setChecked(True);form.addRow(self.continue_errors)
        form.addRow(label('Mỗi mẫu được kiểm tra và ghi nguyên bộ file. Có báo cáo JSON theo lượt, kể cả khi hủy giữa chừng; các mẫu đã xong được giữ lại.','muted',True))
        self.tabs.addTab(output,'Hồ sơ xuất')
        self.status=label(getattr(self,'profile_error',''),'notice',True);root.addWidget(self.status)
        buttons=QDialogButtonBox();buttons.addButton('Hủy',QDialogButtonBox.ButtonRole.RejectRole)
        confirm=buttons.addButton('Xuất hàng loạt',QDialogButtonBox.ButtonRole.AcceptRole);confirm.setObjectName('primary')
        buttons.rejected.connect(self.reject);buttons.accepted.connect(self.apply);root.addWidget(buttons)
        self.profile.currentIndexChanged.connect(self.select_profile);self.select_profile()

    def add_sources(self):
        paths,_=QFileDialog.getOpenFileNames(self,'Chọn mẫu để xuất','','Mẫu thêu (*.muitheu *.png *.jpg *.jpeg *.webp *.svg *.pdf)')
        for path in paths:
            if path not in self.sources:self.sources.append(path);self.files.addItem(path)
        if paths:self.current.setChecked(False)

    def remove_source(self):
        row=self.files.currentRow()
        if row>=0:self.files.takeItem(row);self.sources.pop(row)

    def choose_csv(self):
        if self.artwork is None or not self.artwork.design_info.get('lettering'):
            self.status.setText('Mở hoặc tạo mẫu có nhóm chữ trước khi dùng CSV tên.');return
        path,_=QFileDialog.getOpenFileName(self,'CSV tên UTF-8','','CSV (*.csv *.tsv)')
        if not path:return
        try:headers,self.csv_rows=read_names_csv(path)
        except Exception as exc:self.status.setText(str(exc));return
        self.current.setChecked(True);self.csv_label.setText(f'{Path(path).name} · {len(self.csv_rows)} dòng · '+', '.join(headers))
        self.csv_preview.setColumnCount(len(headers));self.csv_preview.setHorizontalHeaderLabels(headers);self.csv_preview.setRowCount(min(5,len(self.csv_rows)))
        for i,row in enumerate(self.csv_rows[:5]):
            for j,h in enumerate(headers):self.csv_preview.setItem(i,j,QTableWidgetItem(row[h]))
        self.csv_preview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        if '{row}' not in self.naming.text() and '{name}' not in self.naming.text():self.naming.setText('{source}_{row}_{name}_{width}mm')

    def clear_csv(self):self.csv_rows=[];self.csv_label.setText('Chưa chọn CSV');self.csv_preview.setRowCount(0)
    def choose_directory(self):
        path=QFileDialog.getExistingDirectory(self,'Thư mục xuất',self.path.text())
        if path:self.path.setText(path)
    def select_profile(self,*_):
        p=self.profiles[self.profile.currentIndex()];self.profile_name.setText(p.name);self.path.setText(p.directory or str(Path.home()/'Documents/DTEmb'));self.naming.setText(p.naming)
        for fmt,control in self.formats.items():control.setChecked(fmt in p.formats)
    def profile_value(self):return ExportProfile(self.profile_name.text().strip(),tuple(f for f,w in self.formats.items() if w.isChecked()),self.path.text().strip(),self.naming.text().strip())
    def save_profile(self):
        try:
            p=self.profile_value();p.validate();profiles=[q for q in self.profiles if q.name!=p.name]+[p];save_profiles(profiles);self.profiles=profiles
            with QSignalBlocker(self.profile):self.profile.clear();self.profile.addItems([q.name for q in profiles]);self.profile.setCurrentIndex(len(profiles)-1)
            self.status.setText('Đã lưu hồ sơ xuất trên máy.')
        except Exception as exc:self.status.setText(str(exc))
    def apply(self):
        try:
            profile=self.profile_value();profile.validate()
            if not profile.directory:raise DigitizeError('Chọn thư mục xuất.')
            raw=self.widths.text().strip();widths=[float(w.strip()) for w in raw.split(',')] if raw else []
            if len(widths)>10 or any(not 5<=w<=500 for w in widths):raise DigitizeError('Nhập tối đa 10 size từ 5 đến 500 mm, phân cách bằng dấu phẩy.')
            if not self.current.isChecked() and not self.sources:raise DigitizeError('Chọn file đầu vào hoặc bật dùng mẫu hiện tại.')
            if self.csv_rows and not self.current.isChecked():raise DigitizeError('CSV tên dùng với mẫu hiện tại có nhóm chữ.')
            templates={self.templates.item(i,0).data(Qt.ItemDataRole.UserRole):self.templates.item(i,1).text() for i in range(self.templates.rowCount()) if self.templates.item(i,0).checkState()==Qt.CheckState.Checked}
            if self.csv_rows and not templates:raise DigitizeError('Chọn ít nhất một nhóm chữ cho CSV.')
            self.result_data=BatchRequest(Path(profile.directory),self.settings,deepcopy(self.artwork) if self.current.isChecked() else None,list(self.sources),widths,profile.formats,profile.naming,self.csv_rows,templates,self.all_ways.isChecked(),self.overwrite.isChecked(),self.continue_errors.isChecked())
            self.accept()
        except Exception as exc:self.status.setText(str(exc))
