"""Editing transactions, history and canvas/inspector synchronization."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict,replace

from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtGui import QUndoCommand,QUndoStack,QKeySequence
from PySide6.QtWidgets import QDialog,QFrame,QHBoxLayout,QInputDialog,QMenu,QVBoxLayout
from shapely.geometry import LineString,Point,Polygon
from shapely.ops import nearest_points

from .edit_canvas import TOOLS
from .models import DigitizeError
from .object_ops import (add_hole,automatic_rails,fill_hole,merge_regions,satin_geometry,
                         snap_to_region,split_region,translate_region)
from .widgets import FocusedComboBox,button,label,ElidedLabel


def copy_region(region):
    # Shapely geometries and RegionStyle are immutable; source bitmap is shared.
    return replace(region,satin_rails=deepcopy(region.satin_rails),satin_rungs=deepcopy(region.satin_rungs),
                   curves=deepcopy(region.curves),run_paths=deepcopy(region.run_paths),satin_paths=deepcopy(region.satin_paths),font_underlay=dict(region.font_underlay))


class EditCommand(QUndoCommand):
    def __init__(self,window,before,after,title):
        super().__init__(title);self.window=window;self.before=before;self.after=after;self.initial=True
    def undo(self):self.window.restore_edit(self.before)
    def redo(self):
        if self.initial:self.initial=False
        else:self.window.restore_edit(self.after)


class EditorMixin:
    def init_editor(self):
        self.undo_stack=QUndoStack(self);self.undo_stack.setUndoLimit(80)
        self._history_current=None;self._restoring_edit=False;self._selection_from_canvas=False
        self._history_image=None
        self.properties_dialog=None;self.preflight_dialog=None
        self.undo_action=self.undo_stack.createUndoAction(self,"Hoàn tác")
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.redo_action=self.undo_stack.createRedoAction(self,"Làm lại")
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"),QKeySequence("Ctrl+Shift+Z")])
        for action in (self.undo_action,self.redo_action):self.addAction(action)
        bar=QFrame();bar.setObjectName("canvasToolbar");layout=QVBoxLayout(bar)
        layout.setContentsMargins(12,4,12,5);layout.setSpacing(2)
        row=QHBoxLayout();row.setSpacing(6)
        self.edit_tool_combo=FocusedComboBox();self.edit_tool_combo.setAccessibleName("Công cụ chỉnh vùng")
        for key,title in TOOLS.items():self.edit_tool_combo.addItem(title,key)
        self.edit_tool_combo.setMinimumWidth(140);row.addWidget(self.edit_tool_combo,1)
        self.undo_button=button("",self.undo_stack.undo,kind="iconButton",icon_name="undo",tooltip="Hoàn tác · Ctrl+Z")
        self.redo_button=button("",self.undo_stack.redo,kind="iconButton",icon_name="redo",tooltip="Làm lại · Ctrl+Y")
        self.undo_button.setAccessibleName("Hoàn tác");self.redo_button.setAccessibleName("Làm lại")
        row.addWidget(self.undo_button);row.addWidget(self.redo_button)
        self.object_menu_button=button("Vùng",tooltip="Thuộc tính, cắt, gộp, Satin và kiểm tra")
        self.object_menu_button.setMinimumWidth(64)
        menu=QMenu(self.object_menu_button)
        for title,op in (("Thuộc tính vùng…","properties"),("Gộp các vùng cùng màu đang chọn","merge"),
                         ("Xóa vùng đang chọn","delete"),("Dựng hai biên Satin từ vùng","auto_satin"),
                         ("Nhập tọa độ hai biên Satin…","satin_coordinates"),("Chỉnh nút bằng tọa độ…","choose_node"),
                         ("Bỏ điểm vào / ra riêng","clear_anchors")):
            menu.addAction(title,lambda checked=False,key=op:self.editor_operation(key,None))
        menu.addSeparator();menu.addAction("Kiểm tra trước xuất…",self.show_preflight)
        self.object_menu_button.setMenu(menu);row.addWidget(self.object_menu_button);layout.addLayout(row)
        self.edit_hint=ElidedLabel("Ctrl + nhấp chọn vùng / nhóm chữ · Kéo vùng đã chọn để dịch · Space + kéo di chuyển khung");self.edit_hint.setObjectName("muted");layout.addWidget(self.edit_hint)
        self.editor_bar=bar
        parent_layout=self.canvas.parentWidget().layout();parent_layout.insertWidget(parent_layout.indexOf(self.canvas),bar)
        self.edit_tool_combo.currentIndexChanged.connect(self.editor_tool_changed)
        self.canvas.regions_selected.connect(self.editor_select_regions)
        self.canvas.region_edited.connect(self.commit_region)
        self.canvas.objects_moved.connect(self.move_objects)
        self.canvas.operation_requested.connect(self.editor_operation)
        self.canvas.edit_notice.connect(lambda text:self.set_message(text,"notice"))
        self.issue_bar=QFrame();issue_layout=QHBoxLayout(self.issue_bar);issue_layout.setContentsMargins(0,3,0,0)
        self.issue_hint=ElidedLabel("Đang đánh dấu vị trí kiểm tra");self.issue_hint.setObjectName('muted');issue_layout.addWidget(self.issue_hint,1)
        issue_layout.addWidget(button('Sửa vùng…',self.edit_issue))
        issue_layout.addWidget(button('Bỏ đánh dấu',self.canvas.clear_issue,tooltip='Bỏ vòng đánh dấu · Esc trên hình cũng bỏ chọn'))
        layout.addWidget(self.issue_bar);self.issue_bar.hide();self.canvas.issue_changed.connect(self.issue_bar.setVisible)
        self.undo_stack.canUndoChanged.connect(self.undo_button.setEnabled)
        self.undo_stack.canRedoChanged.connect(self.redo_button.setEnabled)
        self.undo_button.setEnabled(False);self.redo_button.setEnabled(False)
        self.properties_button=button("Thuộc tính vùng…",self.show_object_properties)
        self.region_editor.layout().addWidget(self.properties_button)
        self.preflight_button=button("Kiểm tra trước xuất…",self.show_preflight)
        self.layer_panel.layout().itemAt(0).widget().widget().layout().insertWidget(3,self.preflight_button)

    def editor_tool_changed(self,*_):
        tool=self.edit_tool_combo.currentData()
        self.pause_playback()
        if tool!="pan" and self.canvas.mode=="compare":self.set_mode("cad")
        self.canvas.set_tool(tool)
        hints={"pan":"Ctrl + nhấp chọn vùng / nhóm chữ · Kéo vùng đã chọn để dịch · Space + kéo di chuyển khung",
            "select":"Nhấp chọn vùng / nhóm chữ · Ctrl thêm / bỏ chọn · Kéo để dịch · Esc bỏ chọn",
            "nodes":"Kéo nút / tay nắm · Nhấp đôi thêm nút · C đổi cong / góc · Delete xóa nút",
            "knife":"Chọn vùng trước · Nhấp các điểm cắt xuyên biên · Enter kết thúc · Esc hủy",
            "hole":"Chọn vùng trước · Nhấp ít nhất 3 đỉnh nằm trong vùng · Enter kết thúc",
            "fill_hole":"Chọn vùng trước · Nhấp vào lỗ muốn lấp",
            "satin":"Chọn vùng · 4 lần nhấp: đầu/cuối biên A rồi đầu/cuối biên B · Kéo nút để sửa",
            "rung":"Chọn cột Satin · Nhấp từ biên A sang biên B để thêm hướng kim",
            "entry":"Chọn vùng · Nhấp lên biên để đặt điểm vào · Xanh là điểm vào",
            "exit":"Chọn vùng · Nhấp lên biên để đặt điểm ra · Cam là điểm ra"}
        self.edit_hint.setText(hints[tool]);self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)

    def editor_document(self,*,reset=False):
        if not hasattr(self,"undo_stack"):return
        self.canvas.set_document(self.artwork,self.settings(),self.layers)
        self.preflight_button.setEnabled(self.plan is not None and not self.exporting)
        self.editor_bar.setEnabled(self.pending_source is None and not self.exporting)
        if self.plan is None and self.preflight_dialog:self.preflight_dialog.hide()
        if reset:
            self._history_image=self.artwork.image if self.artwork else None
            self.undo_stack.clear();self._history_current=self.edit_snapshot() if self.artwork else None
            self.canvas.set_selection([]);self.canvas.issue_point=None
        if self.properties_dialog and self.properties_dialog.isVisible():
            self.properties_dialog.load_region(self.selected_region(),self.settings(),self.artwork,self.layers,force=reset)

    def editor_selection_changed(self):
        if not hasattr(self,"undo_stack"):return
        region=self.selected_region()
        if not self._selection_from_canvas:self.canvas.set_selection([region.id] if region else [])
        if self.properties_dialog and self.properties_dialog.isVisible():
            self.properties_dialog.load_region(region,self.settings(),self.artwork,self.layers)

    def editor_select_regions(self,ids):
        self._selection_from_canvas=True
        try:
            item=None
            for i in range(self.tree.topLevelItemCount()):
                parent=self.tree.topLevelItem(i)
                for j in range(parent.childCount()):
                    child=parent.child(j)
                    if ids and child.data(0,Qt.ItemDataRole.UserRole+1)==ids[-1]:item=child;parent.setExpanded(True)
            self.tree.setCurrentItem(item)
        finally:self._selection_from_canvas=False

    def edit_snapshot(self):
        generated=self.artwork.vector_info.get('kind')=='generated-lettering'
        artwork=replace(self.artwork,image=self.artwork.image if generated or self._history_image is None else self._history_image,
                        regions=[copy_region(r) for r in self.artwork.regions],
                        layers=[replace(l) for l in self.layers],warnings=list(self.artwork.warnings),vector_info=deepcopy(self.artwork.vector_info))
        artwork.design_info=deepcopy(self.artwork.design_info)
        layers=[replace(l) for l in self.layers];settings=self.settings()
        key=(repr(settings),repr([asdict(l) for l in layers]),artwork.geometry_edited,repr(artwork.design_info),
             tuple((r.id,r.layer_id,r.geometry_px.wkb,r.stitch_type,r.angle_deg,repr(r.style),repr(r.entry_px),repr(r.exit_px),
                    repr(r.satin_rails),repr(r.satin_rungs),repr(r.curves),repr(r.run_paths),repr(r.satin_paths),repr(r.font_underlay)) for r in artwork.regions))
        return artwork,layers,settings,list(self.canvas.selected_ids),key

    def record_edit(self,title="Chỉnh thông số mẫu"):
        if self.artwork is None or not hasattr(self,"undo_stack") or self._restoring_edit:return
        current=self.edit_snapshot();previous=self._history_current
        if previous is not None and current[-1]!=previous[-1]:
            # Selection is navigation, not an undo step. The state preceding
            # an edit must restore the object the user is currently editing.
            previous=(*previous[:3],list(self.canvas.selected_ids),previous[-1])
            self.undo_stack.push(EditCommand(self,previous,current,getattr(self,"_history_label",title)))
        self._history_current=current;self._history_label=title

    def restore_edit(self,snapshot):
        self._restoring_edit=True
        try:
            artwork,layers,settings,selection,_=snapshot
            self.artwork=replace(artwork,regions=[copy_region(r) for r in artwork.regions]);self.layers=[replace(l) for l in layers]
            self.artwork.layers=self.layers;self.apply_settings(settings);self.pending_source=None;self.resegment=False
            if artwork.vector_info.get('kind')=='generated-lettering':
                from PySide6.QtGui import QPixmap
                from .preview import png_bytes
                original=QPixmap();original.loadFromData(png_bytes(artwork.image),'PNG');self.canvas.set_source(original)
            self.populate_layers();self.canvas.set_selection(selection);self.editor_select_regions(selection)
            self.editor_document();self.changed();self._history_current=self.edit_snapshot()
            if self.properties_dialog:self.properties_dialog.load_region(self.selected_region(),settings,self.artwork,self.layers,force=True)
        finally:self._restoring_edit=False

    def commit_regions(self,regions,title,selection=None,*,geometry=True):
        if self.exporting or self.pending_source is not None or not self.artwork:return
        try:
            if not regions:raise DigitizeError("Mẫu cần ít nhất một vùng. Có thể tắt lớp chỉ thay vì xóa toàn bộ mẫu.")
            layer_ids={l.id for l in self.layers}
            for r in regions:
                r.validate()
                if r.layer_id not in layer_ids or not r.geometry_px.is_valid or r.geometry_px.is_empty:raise DigitizeError("Hình học vùng không hợp lệ.")
                x0,y0,x1,y1=r.geometry_px.bounds
                if x0<-.01 or y0<-.01 or x1>self.artwork.image.width+.01 or y1>self.artwork.image.height+.01:
                    raise DigitizeError("Biên vùng vượt khổ mẫu. Đưa nút vào trong khổ hoặc mở rộng file nguồn trước.")
            self.artwork=replace(self.artwork,regions=list(regions),geometry_edited=self.artwork.geometry_edited or geometry)
            selected=list(selection) if selection is not None else list(self.canvas.selected_ids)
            self._history_label=title;self.changed();self.editor_document();self.populate_layers()
            self.canvas.set_selection(selected);self.editor_select_regions(selected)
            if self.properties_dialog:self.properties_dialog.load_region(self.selected_region(),self.settings(),self.artwork,self.layers,force=True)
        except DigitizeError as exc:self.set_message(str(exc),"notice")

    def commit_region(self,region,title="Chỉnh thuộc tính vùng"):
        if not self.artwork or not any(r.id==region.id for r in self.artwork.regions):return
        original=next(r for r in self.artwork.regions if r.id==region.id)
        geometry=not original.geometry_px.equals_exact(region.geometry_px,1e-8)
        if geometry and any(region.id in g.get('region_ids',[]) for g in self.artwork.design_info.get('blend_groups',[])):
            self.set_message('Vùng phối màu cần giữ biên chung. Dùng Khôi phục vùng gốc trong công cụ hiệu ứng để dịch hoặc sửa hình.','notice');return
        self.commit_regions([region if r.id==region.id else r for r in self.artwork.regions],title,[region.id],geometry=geometry)

    def move_objects(self,ids,dx,dy):
        if self.exporting or self.pending_source is not None or self.artwork is None:return
        from .selection import translate_selection
        try:
            art,ids=translate_selection(replace(self.artwork,layers=self.layers),ids,dx,dy)
            if art.regions==self.artwork.regions:return
            self.artwork=art;self.canvas.set_selection(ids);self._history_label='Di chuyển nhóm chữ / vùng';self.changed()
            if art.vector_info.get('kind')=='generated-lettering':
                from PySide6.QtGui import QPixmap
                from .preview import png_bytes
                image=QPixmap();image.loadFromData(png_bytes(art.image),'PNG');self.canvas.original=image
            self.editor_document();self.populate_layers();self.canvas.set_selection(ids);self.editor_select_regions(ids)
            if self.properties_dialog:self.properties_dialog.load_region(self.selected_region(),self.settings(),art,self.layers,force=True)
        except DigitizeError as exc:self.set_message(str(exc),'notice')

    def show_object_properties(self):
        region=self.selected_region()
        if region and any(region.id in g.get('region_ids',[]) for g in self.artwork.design_info.get('blend_groups',[])):
            return self.show_blend()
        from .object_ui import ObjectPropertiesDialog
        if self.properties_dialog is None:
            self.properties_dialog=ObjectPropertiesDialog(self);self.properties_dialog.applied.connect(self.commit_region)
            self.properties_dialog.operation.connect(self.editor_operation)
        self.properties_dialog.load_region(self.selected_region(),self.settings(),self.artwork,self.layers,force=True)
        self.properties_dialog.show();self.properties_dialog.raise_();self.properties_dialog.activateWindow()

    def editor_operation(self,op,data):
        if self.exporting or not self.artwork:return
        region=self.canvas.current_region() or self.selected_region()
        try:
            if op=="properties":return self.show_object_properties()
            if op=='view_cad':self.set_mode('cad');return
            if op.startswith("tool_"):
                self.edit_tool_combo.setCurrentIndex(self.edit_tool_combo.findData(op[5:]));return
            if region is None:raise DigitizeError("Chọn một vùng trên hình bằng công cụ Chọn, hoặc chọn vùng con trong bảng chỉ.")
            selected_ids=self.canvas.selected_ids or [region.id]
            if any(r.satin_paths and r.id in selected_ids for r in self.artwork.regions) and op in ('knife','hole','fill_hole','merge'):
                raise DigitizeError('Cột font gốc cần giữ đường kim đã thiết kế. Sửa nhóm chữ, hoặc đổi sang Tatami trước khi cắt/sửa mảng.')
            if any(any(key in g.get('region_ids',[]) for key in selected_ids) for g in self.artwork.design_info.get('blend_groups',[])) and op in ('knife','hole','fill_hole','merge','delete','satin','auto_satin','satin_coordinates'):
                raise DigitizeError('Khôi phục vùng gốc trong công cụ phối màu trước khi sửa/cắt/xóa hình.')
            ids=self.canvas.selected_ids or [region.id]
            if op=="delete":return self.commit_regions([r for r in self.artwork.regions if r.id not in ids],"Xóa vùng",[])
            if op=="merge":
                selected=[r for r in self.artwork.regions if r.id in ids]
                result=merge_regions(selected)
                return self.commit_regions([result if r.id==result.id else r for r in self.artwork.regions if r.id not in ids or r.id==result.id],"Gộp vùng",[result.id])
            if op=="knife":
                if len(data)<2:raise DigitizeError("Đường cắt cần ít nhất hai điểm và phải đi xuyên biên vùng.")
                pieces=split_region(region,data)
                return self.commit_regions([part for r in self.artwork.regions for part in (pieces if r.id==region.id else [r])],"Cắt vùng",[pieces[0].id])
            if op=="hole":
                if len(data)<3:raise DigitizeError("Lỗ cần ít nhất ba đỉnh.")
                result=add_hole(region,data);title="Tạo lỗ"
            elif op=="fill_hole":result=fill_hole(region,data);title="Lấp lỗ"
            elif op in ("entry","exit"):
                result=replace(region,**{op+"_px":snap_to_region(region,data)});title="Đặt điểm "+("vào" if op=="entry" else "ra")
            elif op=="clear_anchors":result=replace(region,entry_px=None,exit_px=None);title="Bỏ điểm vào / ra riêng"
            elif op=="translate":
                scale=self.settings().width_mm/self.artwork.image.width
                return self.move_objects(selected_ids,data[0]/scale,data[1]/scale)
            elif op in ("satin","auto_satin","satin_coordinates"):
                if op=="auto_satin":rails=automatic_rails(region.geometry_px)
                else:
                    if op=="satin_coordinates":
                        from .object_ui import CoordinatesDialog
                        scale=self.settings().width_mm/self.artwork.image.width
                        rails=region.satin_rails or automatic_rails(region.geometry_px)
                        points=[(f"Biên {name} · {end}",(point[0]*scale,point[1]*scale)) for name,rail in zip(("A","B"),rails) for end,point in (("đầu",rail[0]),("cuối",rail[-1]))]
                        dialog=CoordinatesDialog("Hai biên Satin",points,self.settings().width_mm,self.artwork.height_mm(self.settings().width_mm),self)
                        if dialog.exec()!=QDialog.DialogCode.Accepted:return
                        data=[(x/scale,y/scale) for x,y in dialog.points()]
                    rails=[data[:2],data[2:]]
                    if Point(rails[0][0]).distance(Point(rails[1][0]))>Point(rails[0][0]).distance(Point(rails[1][-1])):rails[1].reverse()
                result=replace(region,satin_rails=rails,satin_rungs=[],curves=None,geometry_px=satin_geometry(rails),stitch_type="satin",entry_px=None,exit_px=None)
                title="Dựng cột Satin"
            elif op=="rung":
                if region.satin_rails is None:raise DigitizeError("Dựng cột Satin trước khi thêm đường định hướng.")
                a,b=map(LineString,region.satin_rails)
                if a.distance(Point(data[0]))+b.distance(Point(data[1]))>a.distance(Point(data[1]))+b.distance(Point(data[0])):data=list(reversed(data))
                rung=[tuple(nearest_points(line,Point(point))[0].coords[0]) for line,point in zip((a,b),data)]
                result=replace(region,satin_rungs=[*region.satin_rungs,rung]);title="Thêm hướng Satin"
            elif op in ("choose_node","node_position"):
                return self.edit_node_coordinates(choose=op=="choose_node")
            else:return
            self.commit_region(result,title)
        except (DigitizeError,ValueError) as exc:self.set_message(str(exc),"notice")

    def edit_node_coordinates(self,*,choose=False):
        from .object_ui import CoordinatesDialog
        if choose or self.canvas._node is None:
            tool="satin" if self.canvas.current_region().satin_rails else "nodes"
            self.edit_tool_combo.setCurrentIndex(self.edit_tool_combo.findData(tool))
            region=self.canvas.current_region();choices=[];keys=[]
            if tool=="satin":
                for j,rail in enumerate(region.satin_rails):
                    for i,_ in enumerate(rail):choices.append(f"Biên {'AB'[j]} · nút {i+1}");keys.append(("rail",j,i))
                for j,rung in enumerate(region.satin_rungs):
                    for i,_ in enumerate(rung):choices.append(f"Hướng {j+1} · đầu {'AB'[i]}");keys.append(("rung",j,i))
            else:
                for j,ring in enumerate(self.canvas._ensure_nodes()):
                    for i,node in enumerate(ring):
                        for h,title in ((0,"nút"),(2,"tay nắm vào"),(4,"tay nắm ra")):
                            choices.append(f"Biên {j+1} · {title} {i+1}");keys.append(("node",j,i,h))
            chosen,ok=QInputDialog.getItem(self,"Chọn nút / tay nắm","Vị trí cần chỉnh",choices,0,False)
            if not ok:return
            self.canvas._node=keys[choices.index(chosen)]
        point=self.canvas.selected_node_point()
        if point is None:return
        scale=self.settings().width_mm/self.artwork.image.width
        dialog=CoordinatesDialog("Tọa độ nút",[("Nút / tay nắm",(point[0]*scale,point[1]*scale))],self.settings().width_mm,self.artwork.height_mm(self.settings().width_mm),self)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            x,y=dialog.points()[0];self.canvas.set_node_point((x/scale,y/scale))

    def show_preflight(self):
        if self.plan is None:
            self.set_message("Chờ đường mũi hợp lệ để kiểm tra trước xuất.","notice");return
        from .object_ui import PreflightDialog
        if self.preflight_dialog:self.preflight_dialog.close();self.preflight_dialog.deleteLater()
        self.preflight_dialog=PreflightDialog(self.plan,self)
        self.preflight_dialog.locate.connect(self.locate_issue);self.preflight_dialog.show();self.preflight_dialog.raise_()

    def locate_issue(self,issue):
        self.set_mode("cad");self.edit_tool_combo.setCurrentIndex(self.edit_tool_combo.findData('select'))
        self.canvas.set_selection([issue.region_id] if issue.region_id else [])
        self.editor_select_regions(self.canvas.selected_ids);self.canvas.focus_issue(issue)
        self.issue_hint.setText(issue.title+' · Sửa vùng hoặc chọn Sửa nút biên; Esc để bỏ đánh dấu')
        if self.preflight_dialog:self.preflight_dialog.hide()
        self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)

    def edit_issue(self):
        if self.selected_region() is None:return
        if any(self.selected_region().id in g.get('region_ids',[]) for g in self.artwork.design_info.get('lettering',[])):
            return self.show_lettering()
        self.show_object_properties()
