"""Object properties and production diagnostics for the native editor."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt,Signal
from PySide6.QtWidgets import (QCheckBox,QDialog,QDialogButtonBox,QFormLayout,QGridLayout,
    QHBoxLayout,QHeaderView,QScrollArea,QTabWidget,QTreeWidget,QTreeWidgetItem,QVBoxLayout,QWidget)

from .models import RegionStyle
from .widgets import FocusedComboBox,button,label,number


UNDERLAYS=(("Theo toàn mẫu","inherit"),("Theo thiết kế font","font"),("Không lót","none"),("Chạy biên","edge"),
    ("Chạy giữa cột","center"),("Zigzag trong cột","zigzag"),("Tatami thưa","tatami"),
    ("Tatami hai hướng","double_tatami"),("Biên + Tatami","edge_tatami"),("Biên + Zigzag","edge_zigzag"))


def combo(items):
    control=FocusedComboBox()
    for title,value in items:control.addItem(title,value)
    return control


class ObjectPropertiesDialog(QDialog):
    applied=Signal(object)
    operation=Signal(str,object)

    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle("Thuộc tính vùng thêu")
        self.setMinimumSize(490,540);self.resize(560,720)
        self.region=None;self.settings=None;self.controls={};self.inherit={}
        root=QVBoxLayout(self);root.setContentsMargins(20,18,20,18);root.setSpacing(12)
        self.title=label("Chọn một vùng trên hình hoặc bảng chỉ","heading",True);root.addWidget(self.title)
        self.description=label("Thông số bỏ chọn dùng giá trị toàn mẫu. Bấm Áp dụng trước khi chuyển sang vùng khác.","muted",True)
        root.addWidget(self.description)
        self.tabs=QTabWidget();root.addWidget(self.tabs,1)
        fill=self.page("Mũi phủ")
        self.mode=combo((("Theo toàn mẫu","inherit"),("Tự động","auto"),("Tatami","tatami"),("Satin","satin"),("Run · theo biên","run")))
        fill.addRow("Loại mũi",self.mode)
        self.add_optional(fill,"angle_deg","Góc Tatami",-180,180,15,"°",0,5)
        self.add_optional(fill,"row_spacing_mm","Khoảng hàng Tatami",.2,2,.4," mm",2,.05)
        self.add_optional(fill,"stitch_length_mm","Dài mũi Tatami / Run",.5,8,3," mm",1,.5)
        self.add_optional(fill,"min_area_mm2","Bỏ vùng nhỏ hơn",0,20,.08," mm²",3,.005)
        self.add_optional(fill,"satin_spacing_mm","Khoảng mũi Satin",.2,2,.4," mm",2,.05)
        self.add_optional(fill,"satin_max_length_mm","Dài mũi Satin tối đa",1,12,7," mm",1,.5)
        self.add_value(fill,"satin_shortening_mm","Ngắn mũi ở góc Satin",0,2,.25," mm",2,.05)
        self.add_value(fill,"satin_shortening_percent","Mức ngắn mũi ở góc",0,50,15," %",0,5)
        fill.addRow(label("Satin đi giữa hai biên; đường định hướng điều khiển hướng kim. Ngắn mũi ở góc được Ink/Stitch xử lý.","muted",True))
        under=self.page("Lót & mép")
        self.underlay=combo(UNDERLAYS);under.addRow("Kiểu lót",self.underlay)
        self.add_value(under,"underlay_spacing_mm","Khoảng hàng / bước lót",.5,5,1.2," mm",2,.1)
        self.add_value(under,"underlay_inset_mm","Lùi lót khỏi biên",0,2,.25," mm",2,.05)
        self.add_optional(under,"underlay_angle_deg","Góc lót Tatami",-180,180,105,"°",0,5)
        self.add_optional(under,"pull_compensation_mm","Bù co đều",0,1,0," mm",2,.05)
        self.add_optional(under,"compensation_left_mm","Bù phía A",0,1,0," mm",2,.05)
        self.add_optional(under,"compensation_right_mm","Bù phía B",0,1,0," mm",2,.05)
        self.add_value(under,"overlap_mm","Chồng vào vùng thêu sau",0,1,0," mm",2,.05)
        self.controls['overlap_mm'].setToolTip("Áp dụng mức lớn hơn giữa chồng mép toàn mẫu và giá trị riêng của vùng. Chỉ lấn vào mảng tiếp giáp sẽ thêu sau.")
        under.addRow(label("Tatami: A/B là hai đầu hàng kim theo góc phủ. Satin: A/B là biên xanh/biên vàng. Chồng mép chỉ dùng cho Tatami, vào vùng nằm sát và thêu sau; giữ nền và lỗ rỗng.","muted",True))
        self.lock=combo((("Theo toàn mẫu",None),("Bật",True),("Tắt",False)))
        self.trim=combo((("Theo toàn mẫu",None),("Bật",True),("Tắt",False)))
        under.addRow("Khóa chỉ đầu / cuối",self.lock);under.addRow("Cắt khi nhảy từ 3 mm",self.trim)
        position=self.page("Điểm & vị trí")
        self.anchors={}
        for key,title in (("entry_px","Điểm vào"),("exit_px","Điểm ra")):
            enabled=QCheckBox(title+" riêng");position.addRow(enabled)
            x=number(0,500,0," mm",2,.1);y=number(0,500,0," mm",2,.1)
            x.setAccessibleName(title+" X");y.setAccessibleName(title+" Y")
            row=QHBoxLayout();row.addWidget(label("X","muted"));row.addWidget(x);row.addWidget(label("Y","muted"));row.addWidget(y)
            position.addRow(row)
            enabled.toggled.connect(x.setEnabled);enabled.toggled.connect(y.setEnabled)
            self.anchors[key]=(enabled,x,y)
        position.addRow(label("Tọa độ mm tính từ góc trên trái mẫu. Điểm nằm trong hoặc trên biên vùng. Đường nối tránh lỗ; không tìm được đường an toàn sẽ cắt và nhảy.","muted",True))
        position.addRow(button("Đặt điểm vào trên hình",lambda:self.operation.emit("tool_entry",None)))
        position.addRow(button("Đặt điểm ra trên hình",lambda:self.operation.emit("tool_exit",None)))
        self.dx=number(-500,500,0," mm",2,.1);self.dy=number(-500,500,0," mm",2,.1)
        position.addRow("Dịch X",self.dx);position.addRow("Dịch Y",self.dy)
        position.addRow(button("Dịch vùng theo X / Y",lambda:self.operation.emit("translate",(self.dx.value(),self.dy.value()))))
        position.addRow(button("Dựng hai biên Satin từ vùng",lambda:self.operation.emit("auto_satin",None)))
        position.addRow(button("Nhập tọa độ hai biên Satin…",lambda:self.operation.emit("satin_coordinates",None)))
        position.addRow(button("Chỉnh nút / tay nắm bằng tọa độ…",lambda:self.operation.emit("choose_node",None)))
        self.error=label("","error",True);self.error.hide();root.addWidget(self.error)
        buttons=QDialogButtonBox()
        reset=buttons.addButton("Về thông số chung",QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(self.reset_style)
        self.apply_button=buttons.addButton("Áp dụng",QDialogButtonBox.ButtonRole.ApplyRole)
        self.apply_button.setObjectName("primary");self.apply_button.clicked.connect(self.apply)
        buttons.addButton("Đóng",QDialogButtonBox.ButtonRole.RejectRole);buttons.rejected.connect(self.hide)
        root.addWidget(buttons)

    def page(self,title):
        scroll=QScrollArea();scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content=QWidget();form=QFormLayout(content);form.setContentsMargins(14,16,14,16)
        form.setSpacing(12);form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        scroll.setWidget(content);self.tabs.addTab(scroll,title)
        return form

    def add_value(self,form,key,title,*args):
        spin=number(*args);spin.setAccessibleName(title);form.addRow(title,spin);self.controls[key]=spin

    def add_optional(self,form,key,title,*args):
        spin=number(*args);spin.setAccessibleName(title)
        check=QCheckBox(title)
        check.setToolTip("Chọn để dùng giá trị riêng; bỏ chọn để theo toàn mẫu.")
        check.toggled.connect(spin.setEnabled);form.addRow(check,spin)
        self.controls[key]=spin;self.inherit[key]=check

    def load_region(self,region,settings,artwork,layers,*,force=False):
        if self.region and region and self.region.id==region.id and self.settings==settings and not force:return
        self.region=region;self.settings=settings;self.artwork=artwork
        self.tabs.setEnabled(region is not None);self.apply_button.setEnabled(region is not None)
        self.title.setText("Chọn một vùng trên hình hoặc bảng chỉ")
        if region is None:return
        layer=next((l for l in layers if l.id==region.layer_id),None)
        index=1+[r.id for r in artwork.regions if r.layer_id==region.layer_id].index(region.id)
        self.title.setText(f"{layer.name if layer else 'Vùng'} · Vùng {index:02d}")
        self.mode.setCurrentIndex(self.mode.findData(region.stitch_type))
        for key,spin in self.controls.items():
            value=region.angle_deg if key=="angle_deg" else getattr(region.style,key)
            inherited=getattr(settings,key,None)
            if key=="angle_deg":inherited=layer.angle_deg if layer and layer.angle_deg is not None else settings.angle_deg
            if key=="underlay_angle_deg":
                inherited=(region.angle_deg if region.angle_deg is not None else layer.angle_deg if layer and layer.angle_deg is not None else settings.angle_deg)+90
                inherited=(inherited+180)%360-180
            if key in ("compensation_left_mm","compensation_right_mm"):inherited=region.style.pull_compensation_mm if region.style.pull_compensation_mm is not None else settings.pull_compensation_mm
            if key in self.inherit:
                self.inherit[key].setChecked(value is not None);spin.setEnabled(value is not None)
                spin.setValue(value if value is not None else inherited if inherited is not None else 0)
            else:spin.setValue(value)
        self.underlay.setCurrentIndex(self.underlay.findData(region.style.underlay_mode))
        self.lock.setCurrentIndex(self.lock.findData(region.style.lock_stitches));self.trim.setCurrentIndex(self.trim.findData(region.style.trim_jumps))
        scale=settings.width_mm/artwork.image.width
        for key,(enabled,x,y) in self.anchors.items():
            point=getattr(region,key);enabled.setChecked(point is not None)
            x.setMaximum(settings.width_mm);y.setMaximum(artwork.height_mm(settings.width_mm))
            x.setValue(point[0]*scale if point else 0);y.setValue(point[1]*scale if point else 0)
            x.setEnabled(point is not None);y.setEnabled(point is not None)
        self.dx.setValue(0);self.dy.setValue(0);self.error.hide()

    def reset_style(self):
        if self.region:self.load_region(replace(self.region,style=RegionStyle(),angle_deg=None,stitch_type="inherit",entry_px=None,exit_px=None),self.settings,self.artwork,self.parent().layers,force=True)

    def apply(self):
        if self.region is None:return
        try:
            values={key:spin.value() if key not in self.inherit or self.inherit[key].isChecked() else None for key,spin in self.controls.items() if key!="angle_deg"}
            style=RegionStyle(**values,underlay_mode=self.underlay.currentData(),lock_stitches=self.lock.currentData(),trim_jumps=self.trim.currentData())
            scale=self.settings.width_mm/self.artwork.image.width
            anchors={key:(x.value()/scale,y.value()/scale) if enabled.isChecked() else None for key,(enabled,x,y) in self.anchors.items()}
            result=replace(self.region,style=style,angle_deg=self.controls["angle_deg"].value() if self.inherit["angle_deg"].isChecked() else None,stitch_type=self.mode.currentData(),**anchors)
            result.validate();self.applied.emit(result)
        except Exception as exc:self.error.setText(str(exc));self.error.show()


class CoordinatesDialog(QDialog):
    """Keyboard alternative for moving nodes and defining a Satin column."""
    def __init__(self,title,points,width,height,parent=None):
        super().__init__(parent);self.setWindowTitle(title);self.spins=[]
        root=QVBoxLayout(self);root.addWidget(label("Tọa độ mm từ góc trên trái mẫu","muted"))
        grid=QGridLayout();root.addLayout(grid)
        for row,(name,(x,y)) in enumerate(points):
            grid.addWidget(label(name),row,0)
            a=number(0,width,x," mm",2,.1);b=number(0,height,y," mm",2,.1)
            a.setAccessibleName(name+" X");b.setAccessibleName(name+" Y")
            grid.addWidget(a,row,1);grid.addWidget(b,row,2);self.spins.append((a,b))
        box=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept);box.rejected.connect(self.reject);root.addWidget(box)

    def points(self):return [(x.value(),y.value()) for x,y in self.spins]


class PreflightDialog(QDialog):
    locate=Signal(object)

    def __init__(self,plan,parent=None):
        super().__init__(parent);self.setWindowTitle("Kiểm tra trước xuất");self.resize(760,570)
        from .preflight import inspect_plan
        self.issues=inspect_plan(plan)
        root=QVBoxLayout(self);root.setContentsMargins(20,18,20,18);root.setSpacing(12)
        root.addWidget(label("Kiểm tra đường kim","heading"))
        counts={severity:sum(i.severity==severity for i in self.issues) for severity in ("error","warning","notice")}
        trims=sum(c.kind=="trim" for c in plan.commands)
        root.addWidget(label(f"{counts['error']} lỗi · {counts['warning']} cảnh báo · {counts['notice']} lưu ý\n{plan.stitch_count:,} mũi · {plan.jump_count:,} nhảy · {trims:,} cắt chỉ".replace(",","."),"muted",True))
        self.tree=QTreeWidget();self.tree.setHeaderLabels(["Mức","Vấn đề","Vùng"])
        self.tree.header().setSectionResizeMode(0,QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(2,QHeaderView.ResizeMode.ResizeToContents)
        names={r.id:f"Vùng {index+1:02d}" for index,r in enumerate(plan.artwork.regions)}
        for index,issue in enumerate(self.issues):
            item=QTreeWidgetItem([{"error":"Lỗi","warning":"Cảnh báo","notice":"Lưu ý"}[issue.severity],issue.title,names.get(issue.region_id,"Toàn mẫu")])
            item.setData(0,Qt.ItemDataRole.UserRole,index);self.tree.addTopLevelItem(item)
        root.addWidget(self.tree,1)
        self.detail=label("Không phát hiện lỗi theo các kiểm tra hiện có." if not self.issues else "Chọn một mục để xem vị trí và cách xử lý.","muted",True);root.addWidget(self.detail)
        root.addWidget(label("Độ phủ được ước tính theo đường kim và sợi 0,38 mm. Vải, chỉ, lót và lực căng có thể làm kết quả thêu khác mô phỏng; cần thêu thử.","notice",True))
        root.addWidget(label('Đến vị trí sẽ đóng bảng này và chọn vùng để sửa. Trên hình: Sửa vùng mở thông số; chọn Sửa nút biên để sửa hình. Bỏ đánh dấu hoặc Esc để thoát vòng đánh dấu.','muted',True))
        row=QHBoxLayout();self.goto=button("Đến vị trí để chỉnh sửa",self.navigate);self.goto.setEnabled(False);row.addWidget(self.goto);row.addStretch();row.addWidget(button("Đóng",self.close));root.addLayout(row)
        self.tree.currentItemChanged.connect(self.selected);self.tree.itemDoubleClicked.connect(lambda *_:self.navigate())

    def selected(self,item,*_):
        if item:
            issue=self.issues[item.data(0,Qt.ItemDataRole.UserRole)]
            self.detail.setText(issue.detail or issue.title);self.goto.setEnabled(bool(issue.region_id))

    def navigate(self):
        item=self.tree.currentItem()
        if item:self.locate.emit(self.issues[item.data(0,Qt.ItemDataRole.UserRole)])
