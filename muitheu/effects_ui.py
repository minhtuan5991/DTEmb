from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox,QColorDialog,QDialogButtonBox,QFormLayout,QHBoxLayout,QLabel,QVBoxLayout)

from .effects import BlendSpec,create_blend,remove_blend
from .engines import generate_plan
from .preview import png_bytes,render_preview
from .product_ui import PreviewDialog
from .theme import swatch
from .widgets import button,label,number


class BlendDialog(PreviewDialog):
    def __init__(self,artwork,settings,region_id,group=None,parent=None):
        super().__init__(parent);self.setWindowTitle('Phối hai màu theo hàng · thử nghiệm');self.resize(790,700);self.setMinimumSize(630,580)
        self.artwork=deepcopy(artwork);self.settings=deepcopy(settings);self.region_id=region_id;self.group=group;self.result_data=None
        spec=BlendSpec(**group['spec']) if group else BlendSpec()
        self.color_b=next((l.color for l in artwork.layers if group and l.id==group['second_layer_id']),'#eb9b38')
        root=QVBoxLayout(self);root.setContentsMargins(20,18,20,18);root.setSpacing(10)
        root.addWidget(label('Phối hai màu từ cùng mảng thêu','heading'))
        root.addWidget(label('Mỗi hàng kim thuộc một màu. Tỷ lệ chuyển dần từ màu lớp đang chọn sang màu thứ hai; khoảng hàng tổng được giữ và tính lại khi đổi size.','muted',True))
        form=QFormLayout();root.addLayout(form)
        self.color_button=button('Chọn màu thứ hai',self.pick_color);self.color_button.setIcon(swatch(self.color_b));form.addRow('Màu chỉ cuối',self.color_button)
        self.overrides={};self.values={}
        for key,title,lo,hi,value,suffix,decimals,step in (
            ('spacing_mm','Khoảng hàng riêng',.2,2,spec.spacing_mm or settings.row_spacing_mm,' mm',2,.05),
            ('length_mm','Dài mũi riêng',.5,8,spec.length_mm or settings.stitch_length_mm,' mm',1,.5),
            ('angle_deg','Góc hàng riêng',-180,180,spec.angle_deg if spec.angle_deg is not None else settings.angle_deg,'°',0,5)):
            check=QCheckBox(title);spin=number(lo,hi,value,suffix,decimals,step);check.setChecked(getattr(spec,key) is not None);spin.setEnabled(check.isChecked());check.toggled.connect(spin.setEnabled)
            check.toggled.connect(self.queue_preview);spin.valueChanged.connect(self.queue_preview);form.addRow(check,spin);self.overrides[key]=check;self.values[key]=spin
        self.smooth=QCheckBox('Chuyển màu êm ở hai đầu');self.smooth.setChecked(spec.smooth);form.addRow(self.smooth)
        self.underlay=QCheckBox('Thêm một lớp lót Tatami thưa');self.underlay.setChecked(spec.underlay);form.addRow(self.underlay)
        self.preview_label=QLabel('Đang tạo mũi phối màu…');self.preview_label.setMinimumSize(300,240);self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter);self.preview_label.setStyleSheet('background:#fcfbf5;border:1px solid #dce2db;');root.addWidget(self.preview_label,1)
        self.status=label('','muted',True);root.addWidget(self.status)
        root.addWidget(label('Hiệu ứng dùng biên mảng nguồn; bù co/chồng mép riêng của mũi phủ chưa áp dụng trong kiểu phối này. Có thể tăng nhảy/cắt chỉ. Chỉnh mật độ, góc và lót tại đây; kiểm tra CAD và thêu thử.','notice',True))
        controls=QDialogButtonBox();controls.addButton('Hủy',QDialogButtonBox.ButtonRole.RejectRole)
        self.apply_button=controls.addButton('Áp dụng hiệu ứng',QDialogButtonBox.ButtonRole.AcceptRole);self.apply_button.setObjectName('primary')
        if group:controls.addButton('Khôi phục vùng gốc',QDialogButtonBox.ButtonRole.ResetRole).clicked.connect(self.restore_original)
        controls.rejected.connect(self.reject);controls.accepted.connect(self.apply);root.addWidget(controls)
        self.smooth.toggled.connect(self.queue_preview);self.underlay.toggled.connect(self.queue_preview);self.queue_preview()

    def pick_color(self):
        color=QColorDialog.getColor(QColor(self.color_b),self,'Màu chỉ thứ hai')
        if color.isValid():self.color_b=color.name();self.color_button.setIcon(swatch(self.color_b));self.queue_preview()
    def queue_preview(self,*_):
        if hasattr(self,'apply_button'):self.apply_button.setEnabled(False)
        super().queue_preview()
    def draft(self):
        spec=BlendSpec(**{k:self.values[k].value() if self.overrides[k].isChecked() else None for k in self.values},smooth=self.smooth.isChecked(),underlay=self.underlay.isChecked())
        return create_blend(self.artwork,self.settings,self.region_id,self.color_b,spec,group_id=self.group['id'] if self.group else None)
    def render_draft(self):
        try:art,cfg,_=self.draft()
        except Exception as exc:self.status.setText(str(exc));return
        self.status.setText('Đang tạo mũi hai màu…')
        def factory(cancel):
            def work(progress):
                plan=generate_plan(art,cfg,layers=art.layers,cancel=cancel)
                return png_bytes(render_preview(plan,cancel=cancel)),f'{plan.stitch_count:,} mũi · {plan.jump_count:,} nhảy · {sum(c.kind=="trim" for c in plan.commands):,} cắt chỉ'
            return work
        self.start_preview(factory)
    def preview_ready(self,token,result):
        super().preview_ready(token,result)
        if token==self.preview_token:self.apply_button.setEnabled(True)
    def apply(self):
        try:self.result_data=(*self.draft(),'Phối hai màu');self.accept()
        except Exception as exc:self.status.setText(str(exc))
    def restore_original(self):
        art,cfg=remove_blend(self.artwork,self.settings,self.group['id']);self.result_data=(art,cfg,None,'Khôi phục vùng trước phối màu');self.accept()
