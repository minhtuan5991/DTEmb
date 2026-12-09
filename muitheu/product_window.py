"""Integrate productivity tools without changing the editor's document lifecycle."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction,QKeySequence,QPixmap
from PySide6.QtWidgets import QDialog

from .models import Settings
from .preview import png_bytes,render_preview
from .productivity import blank_artwork,run_batch


class ProductivityMixin:
    def make_productivity_menu(self,bar):
        menu=bar.addMenu('Năng suất');self.product_actions=[]
        for text,shortcut,callback in (
            ('Chữ thêu / sửa nhóm chữ…','Ctrl+L',self.show_lettering),
            ('Chèn nhóm chữ mới…','Ctrl+Shift+L',lambda checked=False:self.show_lettering(new_group=True)),
            ('Mẫu chữ mới…','Ctrl+N',lambda checked=False:self.show_lettering(new_document=True)),
            ('Bảng chỉ & phối màu…','',self.show_colorways),
            ('Hồ sơ xưởng & xuất hàng loạt…','Ctrl+Shift+E',self.show_batch)):
            action=QAction(text,self)
            if shortcut:action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(callback);menu.addAction(action);self.product_actions.append(action)
        self.product_menu=menu
        menu.addSeparator();action=menu.addAction('Phối hai màu theo hàng · thử nghiệm…',self.show_blend);self.product_actions.append(action)

    def show_blend(self,*_):
        if self.exporting or self.artwork is None:return
        from .effects_ui import BlendDialog
        from PySide6.QtWidgets import QInputDialog
        region=self.selected_region();groups=self.artwork.design_info.get('blend_groups',[])
        group=next((g for g in groups if region and region.id in g.get('region_ids',[])),None)
        if region is None and len(groups)==1:group=groups[0]
        if region is None and len(groups)>1:
            choice,ok=QInputDialog.getItem(self,'Chọn hiệu ứng','Vùng cần chỉnh',[f'Phối màu {i+1}' for i in range(len(groups))],0,False)
            if not ok:return
            group=groups[int(choice.split()[-1])-1]
        if region is None and group is None:self.set_message('Chọn một vùng Tatami trên hình hoặc trong bảng chỉ.','notice');return
        art=replace(self.artwork,layers=[replace(l) for l in self.layers])
        dialog=BlendDialog(art,self.settings(),region.id if region else group['region_ids'][0],group,self)
        if dialog.exec()==QDialog.DialogCode.Accepted and dialog.result_data:
            art,cfg,key,title=dialog.result_data;self.commit_product_document(art,cfg,title)
        dialog.deleteLater()

    def show_lettering(self,checked=False,*,new_document=False,new_group=False):
        if self.exporting:return
        from .product_ui import LetteringDialog
        if self.artwork is None:new_document=True
        if new_document:
            if not self.may_discard():return
            artwork=blank_artwork();cfg=replace(self.settings(),width_mm=200,hoop_width_mm=200,hoop_height_mm=200,engine='inkstitch')
        else:artwork=replace(self.artwork,layers=[replace(l) for l in self.layers]);cfg=self.settings()
        selected=self.selected_region();group=None
        if not new_document and selected and not new_group:
            group=next((g for g in artwork.design_info.get('lettering',[]) if selected.id in g.get('region_ids',[])),None)
        if not new_document and not new_group and selected is None and len(artwork.design_info.get('lettering',[]))==1:
            group=artwork.design_info['lettering'][0]
        dialog=LetteringDialog(artwork,cfg,group,self,new_document=new_document)
        if dialog.exec()==QDialog.DialogCode.Accepted and dialog.result_data:
            artwork,cfg,warnings,key=dialog.result_data
            if new_document:artwork.source_name=dialog.spec().text.split('\n')[0][:80]
            self.commit_product_document(artwork,cfg,'Tạo / sửa nhóm chữ',new_document=new_document)
            block=next(g for g in artwork.design_info['lettering'] if g['id']==key)
            self.canvas.set_selection(block['region_ids']);self.editor_select_regions(block['region_ids'])
            if warnings:self.set_message(' · '.join(warnings),'notice')
        dialog.deleteLater()

    def commit_product_document(self,artwork,settings,title,*,new_document=False):
        self.cancel_event.set();self.timer.stop()
        self.artwork=artwork;self.layers=[replace(l) for l in artwork.layers];self.pending_source=None;self.resegment=False
        self.apply_settings(settings)
        if new_document:self.project_path=None;self.undo_stack.clear();self._history_current=None;self.canvas.fit()
        original=QPixmap();original.loadFromData(png_bytes(artwork.image),'PNG');self.canvas.set_source(original)
        self._history_label=title;self.changed();self.populate_layers();self.editor_document(reset=new_document)
        self.update_artwork_controls(original)

    def show_colorways(self,*_):
        if self.exporting or self.artwork is None:return
        from .product_ui import ColorwaysDialog
        dialog=ColorwaysDialog(self.artwork,self.layers,self.plan,self)
        if dialog.exec()==QDialog.DialogCode.Accepted and dialog.result_data:
            artwork,layers=dialog.result_data;old_plan=self.plan
            self.artwork=artwork;self.layers=layers;self._history_label='Đổi bảng chỉ / phối màu';self.changed();self.populate_layers()
            if old_plan is not None:
                self.timer.stop();self.start_palette_preview(old_plan)
        dialog.deleteLater()

    def start_palette_preview(self,old_plan):
        from .ui import Task
        token=self.token;cancel=self.cancel_event;art=deepcopy(self.artwork);layers=deepcopy(self.layers)
        plan=replace(old_plan,artwork=art,layers=layers)
        def work(progress):
            progress(30,'Đang cập nhật phối màu từ đường kim đã có…')
            return art,plan,layers,png_bytes(art.image),png_bytes(render_preview(plan,cancel=cancel)),png_bytes(render_preview(plan,cancel=cancel,style='cad'))
        task=Task(token,work);task.signals.done.connect(self.build_done);task.signals.error.connect(self.work_error);task.signals.cancelled.connect(self.work_cancelled);self.start_task(task)

    def show_batch(self,*_):
        if self.exporting:return
        from .product_ui import BatchDialog
        from .ui import Task
        art=replace(self.artwork,layers=[replace(l) for l in self.layers]) if self.artwork else None
        dialog=BatchDialog(art,self.settings(),self)
        if dialog.exec()!=QDialog.DialogCode.Accepted or dialog.result_data is None:dialog.deleteLater();return
        request=dialog.result_data;dialog.deleteLater()
        self.timer.stop();self.cancel_event.set();self.token+=1;self.cancel_event=Event();cancel=self.cancel_event
        self.exporting=True;self.pause_playback();self.export_button.setEnabled(False);self.set_controls(False)
        self.cancel_button.setVisible(True);self.cancel_button.setEnabled(True)
        task=Task(self.token,lambda progress:run_batch(request,cancel=cancel,progress=progress))
        task.signals.done.connect(self.batch_done);task.signals.error.connect(self.work_error);task.signals.cancelled.connect(self.work_cancelled);self.start_task(task)

    def batch_done(self,token,result):
        if token!=self.token:return
        self.last_batch_result=result;self.exporting=False;self.set_controls(True);self.editor_document()
        self.export_button.setEnabled(self.plan is not None);self.cancel_button.hide();self.progress.hide()
        completed=sum(r['status']=='ok' for r in result['jobs']);failed=sum(r['status']=='error' for r in result['jobs'])
        self.work_label.setText(f'Đã xuất {completed}/{len(result["jobs"])} mẫu')
        self.set_message(f'Xuất hàng loạt: {completed} thành công, {failed} lỗi. Báo cáo: '+result['manifest'],'notice' if failed else 'muted')
