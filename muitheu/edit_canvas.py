"""Selection and vector editing on the same millimetre canvas as the stitches."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from math import hypot

from PySide6.QtCore import QPointF,QRectF,Qt,Signal
from PySide6.QtGui import QColor,QFont,QPainter,QPainterPath,QPen,QTransform
from PySide6.QtWidgets import QApplication,QMenu
from shapely.geometry import Point,LineString
from shapely.ops import nearest_points

from .canvas import StitchCanvas
from .models import DigitizeError
from .selection import clamped_delta,selection_bounds,selection_unit,expand_selection
from .object_ops import (geometry_from_nodes,moved_node,nodes_from_geometry,polygons,
                         satin_geometry,toggle_curve,translate_region)


TOOLS={"pan":"Di chuyển khung","select":"Chọn / di chuyển vùng","nodes":"Sửa nút biên",
       "knife":"Cắt vùng","hole":"Tạo lỗ","fill_hole":"Lấp lỗ","satin":"Vẽ / sửa cột Satin",
       "rung":"Thêm hướng Satin","entry":"Đặt điểm vào","exit":"Đặt điểm ra"}


class EditableCanvas(StitchCanvas):
    regions_selected=Signal(object)
    region_edited=Signal(object,str)
    operation_requested=Signal(str,object)
    edit_notice=Signal(str)
    node_selected=Signal(object)
    objects_moved=Signal(object,float,float)
    issue_changed=Signal(bool)

    def __init__(self,parent=None):
        super().__init__(parent)
        self.artwork=None;self.edit_settings=None;self.edit_layers=[];self.tool="pan";self.selected_ids=[]
        self._drawing=[];self._hover=None;self._nodes=None;self._node=None;self._moving=None
        self._ghost=None;self._edit_start=None;self._shape_cache={};self._ignore_release=False;self._space_pan=False
        self.issue_point=None
        self._moving_regions=[];self._ghosts={};self._start_screen=None;self._drag_active=False;self._toggle_off=[]

    def set_document(self,artwork,settings,layers):
        changed=self.artwork is not artwork
        self.artwork=artwork;self.edit_settings=settings;self.edit_layers=layers
        self.selected_ids=[key for key in self.selected_ids if any(r.id==key for r in artwork.regions)] if artwork else []
        if changed:
            self._shape_cache.clear();self._nodes=None
            if not self.selected_ids:self._node=None
        self.update()

    def set_tool(self,tool):
        self.tool=tool;self._drawing=[];self._nodes=None;self._node=None;self._ghost=None;self._moving=None
        self._moving_regions=[];self._ghosts={};self._toggle_off=[];self._drag_active=False
        self.setCursor(Qt.CursorShape.OpenHandCursor if tool=="pan" else Qt.CursorShape.CrossCursor if tool not in ("select","nodes","satin") else Qt.CursorShape.ArrowCursor)
        self.update()

    def set_selection(self,ids):
        if self.selected_ids!=list(ids):self._nodes=None;self._node=None;self._ghost=None
        self.selected_ids=list(ids);self.update()

    def current_region(self):
        return next((r for r in self.artwork.regions if self.selected_ids and r.id==self.selected_ids[-1]),None) if self.artwork else None

    def view_geometry(self):
        if self.plan is not None:return super().view_geometry()
        if self.artwork is None or self.edit_settings is None:return None
        width=self.edit_settings.width_mm;height=self.artwork.height_mm(width)
        area=QRectF(self.rect()).adjusted(self.RULER+32,52,-32,-30)
        scale=min(max(40,area.width())/width,max(40,area.height())/height)*self.zoom
        center=area.center()+self.pan
        return {"scale":scale,"center":center,"left":center.x()-width*scale/2,"top":center.y()-height*scale/2,
                "width":width,"height":height,"gap":0,"compare":False,"area":area}

    def to_source(self,point,clamp=False):
        g=self.view_geometry()
        if not g or not self.artwork:return None
        factor=g["width"]/self.artwork.image.width
        left=g['left']
        if g['compare']:
            right=g['center'].x()+g['gap']*g['scale']/2
            if point.x()>=right:left=right
        x=(point.x()-left)/g["scale"]/factor;y=(point.y()-g["top"])/g["scale"]/factor
        if clamp:x=max(0,min(self.artwork.image.width,x));y=max(0,min(self.artwork.image.height,y))
        return x,y

    def to_screen(self,point):
        g=self.view_geometry();factor=g["scale"]*g["width"]/self.artwork.image.width
        return QPointF(g["left"]+point[0]*factor,g["top"]+point[1]*factor)

    def _hit_region(self,point):
        enabled={l.id for l in self.edit_layers if l.enabled}
        candidates=[r for layer in self.edit_layers for r in self.artwork.regions if r.layer_id==layer.id and r.layer_id in enabled]
        target=Point(point)
        groups={key:g for g in self.artwork.design_info.get('lettering',[]) for key in g.get('region_ids',[])}
        tested=set()
        for r in reversed(candidates):
            if r.id in groups:
                group=groups[r.id]
                if group['id'] in tested:continue
                tested.add(group['id']);members=[member for member in candidates if member.id in group['region_ids']]
                x0,y0,x1,y1=selection_bounds(members)
                if x0<=point[0]<=x1 and y0<=point[1]<=y1:return r
                continue
            if r.geometry_px.covers(target):return r
        tolerance=4/(self.view_geometry()['scale']*self.edit_settings.width_mm/self.artwork.image.width)
        nearby=[r for r in reversed(candidates) if r.geometry_px.distance(target)<=tolerance]
        if nearby:return min(nearby,key=lambda r:r.geometry_px.distance(target))
        return None

    def _ensure_nodes(self):
        region=self.current_region()
        if region and region.satin_paths:
            raise DigitizeError('Cột chữ gốc giữ đường kim của font. Sửa nhóm chữ từ menu Năng suất, hoặc đổi vùng này sang Tatami trước khi sửa biên.')
        if region and any(region.id in g.get('region_ids',[]) for g in self.artwork.design_info.get('blend_groups',[])):
            raise DigitizeError('Vùng hiệu ứng cần giữ biên chung. Khôi phục vùng gốc trong công cụ phối màu trước khi sửa nút.')
        if region and self._nodes is None:
            scale=self.edit_settings.width_mm/self.artwork.image.width
            self._nodes=deepcopy(region.curves) if region.curves else nodes_from_geometry(region.geometry_px,.025/scale)
        return self._nodes

    def _hit_node(self,position):
        region=self.current_region()
        if not region:return None
        choices=[]
        if self.tool=="satin" and region.satin_rails:
            for rail,points in enumerate(region.satin_rails):
                for index,p in enumerate(points):choices.append(((self.to_screen(p)-position).manhattanLength(),("rail",rail,index)))
            for rung,points in enumerate(region.satin_rungs):
                for index,p in enumerate(points):choices.append(((self.to_screen(p)-position).manhattanLength(),("rung",rung,index)))
        elif self.tool=="nodes":
            data=self._ensure_nodes()
            for ring,nodes in enumerate(data):
                for index,node in enumerate(nodes):
                    for handle in (0,2,4):
                        if handle and node[handle:handle+2]==node[:2]:continue
                        choices.append(((self.to_screen(node[handle:handle+2])-position).manhattanLength(),("node",ring,index,handle)))
        if not choices:return None
        distance,selected=min(choices,key=lambda pair:pair[0])
        return selected if distance<=12 else None

    def mousePressEvent(self,event):
        if not self.artwork or event.button()==Qt.MouseButton.MiddleButton or self._space_pan:
            self._moving=None;super().mousePressEvent(event);return
        if event.button()!=Qt.MouseButton.LeftButton:return super().mousePressEvent(event)
        control=bool(event.modifiers()&Qt.KeyboardModifier.ControlModifier)
        point=self.to_source(event.position(),True)
        hit=self._hit_region(point) if control or self.tool in ('select','pan') else None
        selected_hit=hit is not None and hit.id in self.selected_ids
        if self.tool=='pan' and not control and not selected_hit:
            return super().mousePressEvent(event)
        if control and self.mode=='compare':
            self.operation_requested.emit('view_cad',None)
            self.pan+=event.position()-self.to_screen(point)
        self.setFocus(Qt.FocusReason.MouseFocusReason);self._edit_start=self.to_source(event.position(),False)
        if control:self._drawing=[]
        self._start_screen=event.position();self._drag_active=False;self._toggle_off=[];self._moving_regions=[];self._ghosts={}
        try:
            if self.tool in ("nodes","satin") and not control:
                self._node=self._hit_node(event.position())
                if self._node:
                    self._moving=deepcopy(self.current_region());self.node_selected.emit(self.selected_node_point());event.accept();return
            if self.tool=="select" or control or self.tool=='pan' and selected_hit:
                self._node=None;region=hit;unit=selection_unit(self.artwork,region.id) if region else []
                ids=expand_selection(self.artwork,self.selected_ids) if control or selected_hit else []
                if region:
                    if control and set(unit).issubset(ids):self._toggle_off=unit
                    ids=list(dict.fromkeys([*ids,*unit]))
                self.set_selection(ids);self.regions_selected.emit(ids)
                self._moving=deepcopy(region) if region else None
                self._moving_regions=[deepcopy(r) for r in self.artwork.regions if r.id in ids] if region else []
            elif self.tool in ("entry","exit","fill_hole"):
                if not self.current_region():
                    r=self._hit_region(point)
                    if r:self.set_selection([r.id]);self.regions_selected.emit([r.id])
                if self.current_region():self.operation_requested.emit(self.tool,point)
            elif self.tool in ("nodes","satin") and not self.current_region():
                r=self._hit_region(point)
                if r:self.set_selection([r.id]);self.regions_selected.emit([r.id])
            event.accept();self.update()
        except DigitizeError as exc:self.edit_notice.emit(str(exc))

    def mouseMoveEvent(self,event):
        self._hover=self.to_source(event.position(),True) if self.artwork else None
        if (self.tool=="pan" and self._moving is None) or self._space_pan or event.buttons()&Qt.MouseButton.MiddleButton:
            if self._drag is not None and self.artwork:
                self.pan+=event.position()-self._drag;self._drag=event.position();self.update();return
            return super().mouseMoveEvent(event)
        if self._moving is not None and event.buttons()&Qt.MouseButton.LeftButton:
            try:
                if not self._node and not self._drag_active:
                    if (event.position()-self._start_screen).manhattanLength()<QApplication.startDragDistance():return
                    self._drag_active=True;self._toggle_off=[]
                point=self._hover if self._node else self.to_source(event.position(),False);region=self._moving
                if self._node:
                    if self._node[0]=="node":
                        _,ring,index,handle=self._node
                        data=deepcopy(region.curves) if region.curves else nodes_from_geometry(region.geometry_px,.025/(self.edit_settings.width_mm/self.artwork.image.width))
                        self._nodes=moved_node(data,ring,index,point,handle if handle else None)
                        self._ghost=replace(region,geometry_px=geometry_from_nodes(self._nodes),curves=deepcopy(self._nodes),satin_rails=None,satin_rungs=[])
                    else:
                        kind,ring,index=self._node;rails=deepcopy(region.satin_rails);rungs=deepcopy(region.satin_rungs)
                        if kind=="rail":rails[ring][index]=point
                        else:
                            p=nearest_points(LineString(rails[index]),Point(point))[0];rungs[ring][index]=(p.x,p.y)
                        self._ghost=replace(region,satin_rails=rails,satin_rungs=rungs,geometry_px=satin_geometry(rails),curves=None,stitch_type="satin")
                else:
                    dx,dy=clamped_delta(self.artwork,self._moving_regions,point[0]-self._edit_start[0],point[1]-self._edit_start[1])
                    self._move_delta=(dx,dy)
                    self._ghosts={r.id:translate_region(r,dx,dy) for r in self._moving_regions}
                    self._ghost=self._ghosts[region.id]
            except DigitizeError:self._ghost=None
        self.update()

    def mouseReleaseEvent(self,event):
        if self._ignore_release:self._ignore_release=False;return
        if self._moving is None and self.tool=="pan" or self._space_pan or event.button()==Qt.MouseButton.MiddleButton or not self.artwork:
            return super().mouseReleaseEvent(event)
        if self._moving is not None:
            if self._drag_active and self._moving_regions and self._ghosts:
                self.objects_moved.emit([r.id for r in self._moving_regions],*self._move_delta)
            elif self._toggle_off:
                ids=[key for key in self.selected_ids if key not in self._toggle_off]
                self.set_selection(ids);self.regions_selected.emit(ids)
            elif self._ghost is not None:
                self.region_edited.emit(self._ghost,"Chỉnh nút" if self._node else "Di chuyển vùng")
            elif self._node and self._edit_start and self._hover and hypot(self._edit_start[0]-self._hover[0],self._edit_start[1]-self._hover[1])>.5:
                self.edit_notice.emit("Biên vừa kéo bị giao nhau. Vùng được giữ nguyên; thử vị trí khác.")
            self._moving=self._ghost=None;self._moving_regions=[];self._ghosts={};self._toggle_off=[];self._drag_active=False;self.update();return
        if self.tool in ("knife","hole","satin","rung") and self.current_region():
            point=self.to_source(event.position(),True)
            self._drawing.append(point)
            if (self.tool=="satin" and len(self._drawing)==4) or (self.tool=="rung" and len(self._drawing)==2):self.finish_drawing()
        self.update()

    def finish_drawing(self):
        points=self._drawing;self._drawing=[]
        if points:self.operation_requested.emit(self.tool,points)
        self.update()

    def mouseDoubleClickEvent(self,event):
        if self.tool in ("knife","hole"):
            self.finish_drawing();self._ignore_release=True;return
        if self.tool=="nodes":self.insert_node(self.to_source(event.position(),True));return
        if self.tool=="satin" and self.current_region() and self.current_region().satin_rails:
            self.insert_rail_node(self.to_source(event.position(),True));return
        super().mouseDoubleClickEvent(event)

    def selected_node_point(self):
        if not self._node:return None
        kind,ring,index,*handle=self._node
        if kind=="node":return tuple(self._ensure_nodes()[ring][index][(handle[0] if handle else 0):][:2])
        region=self.current_region()
        return tuple((region.satin_rails if kind=="rail" else region.satin_rungs)[ring][index])

    def set_node_point(self,point):
        region=self.current_region()
        if not region or not self._node:return
        kind,ring,index,*handles=self._node
        if kind=="node":
            data=moved_node(self._ensure_nodes(),ring,index,point,handles[0] if handles and handles[0] else None)
            updated=replace(region,geometry_px=geometry_from_nodes(data),curves=data,satin_rails=None,satin_rungs=[])
        else:
            rails=deepcopy(region.satin_rails);rungs=deepcopy(region.satin_rungs)
            if kind=="rail":rails[ring][index]=point
            else:
                p=nearest_points(LineString(rails[index]),Point(point))[0];rungs[ring][index]=(p.x,p.y)
            updated=replace(region,satin_rails=rails,satin_rungs=rungs,geometry_px=satin_geometry(rails))
        self.region_edited.emit(updated,"Chỉnh nút");self._nodes=None;self.update()

    def insert_node(self,point):
        try:
            data=deepcopy(self._ensure_nodes());region=self.current_region();best=None
            for ring,nodes in enumerate(data):
                for i,(a,b) in enumerate(zip(nodes,nodes[1:]+nodes[:1])):
                    distance=LineString([a[:2],b[:2]]).distance(Point(point))
                    if best is None or distance<best[0]:best=(distance,ring,i)
            if best is None:return
            _,ring,index=best;data[ring].insert(index+1,[*point,*point,*point])
            self.region_edited.emit(replace(region,geometry_px=geometry_from_nodes(data),curves=data,satin_rails=None,satin_rungs=[]),"Thêm nút")
            self._nodes=None
        except DigitizeError as exc:self.edit_notice.emit(str(exc))

    def insert_rail_node(self,point):
        region=self.current_region();rails=deepcopy(region.satin_rails)
        _,ring,index=min((LineString([a,b]).distance(Point(point)),j,i) for j,rail in enumerate(rails) for i,(a,b) in enumerate(zip(rail,rail[1:])))
        rails[ring].insert(index+1,point)
        try:self.region_edited.emit(replace(region,satin_rails=rails,geometry_px=satin_geometry(rails)),"Thêm nút Satin")
        except DigitizeError as exc:self.edit_notice.emit(str(exc))

    def remove_node(self):
        if not self._node:return self.operation_requested.emit("delete",None)
        region=self.current_region();kind,ring,index,*_=self._node
        try:
            if kind=="node":
                data=deepcopy(self._ensure_nodes());data[ring].pop(index)
                updated=replace(region,geometry_px=geometry_from_nodes(data),curves=data)
            else:
                rails=deepcopy(region.satin_rails);rungs=deepcopy(region.satin_rungs)
                if kind=="rail":rails[ring].pop(index)
                else:rungs.pop(ring)
                if any(len(rail)<2 for rail in rails):raise DigitizeError("Mỗi biên Satin cần ít nhất hai nút.")
                updated=replace(region,satin_rails=rails,satin_rungs=rungs,geometry_px=satin_geometry(rails))
            self.region_edited.emit(updated,"Xóa nút");self._nodes=None;self._node=None
        except DigitizeError as exc:self.edit_notice.emit(str(exc))

    def curve_node(self):
        if self.tool!="nodes" or not self._node:return
        _,ring,index,*_=self._node
        try:
            data=toggle_curve(self._ensure_nodes(),ring,index)
            self.region_edited.emit(replace(self.current_region(),geometry_px=geometry_from_nodes(data),curves=data),"Đổi nút cong / góc")
            self._nodes=None
        except DigitizeError as exc:self.edit_notice.emit(str(exc))

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Space:self._space_pan=True;return
        if event.key()==Qt.Key.Key_Escape:
            active=bool(self._drawing or self._moving)
            self._drawing=[];self._ghost=self._moving=None;self._moving_regions=[];self._ghosts={};self._toggle_off=[];self._drag_active=False
            self.clear_issue()
            if not active:self.set_selection([]);self.regions_selected.emit([])
            self.update();return
        if event.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter) and self._drawing:self.finish_drawing();return
        if event.key()==Qt.Key.Key_Delete and self.tool!="pan":self.remove_node();return
        if event.key()==Qt.Key.Key_C and self.tool=="nodes":self.curve_node();return
        directions={Qt.Key.Key_Left:(-1,0),Qt.Key.Key_Right:(1,0),Qt.Key.Key_Up:(0,-1),Qt.Key.Key_Down:(0,1)}
        if event.key() in directions and self.selected_ids and self._node is None:
            dx,dy=directions[event.key()];step=(1 if event.modifiers()&Qt.KeyboardModifier.ShiftModifier else .1)/(self.edit_settings.width_mm/self.artwork.image.width)
            self.objects_moved.emit(self.selected_ids,dx*step,dy*step);return
        if event.key() in directions and self._node:
            point=self.selected_node_point();dx,dy=directions[event.key()];step=(1 if event.modifiers()&Qt.KeyboardModifier.ShiftModifier else .1)/(self.edit_settings.width_mm/self.artwork.image.width)
            try:self.set_node_point((point[0]+dx*step,point[1]+dy*step))
            except DigitizeError as exc:self.edit_notice.emit(str(exc))
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self,event):
        if event.key()==Qt.Key.Key_Space:self._space_pan=False
        super().keyReleaseEvent(event)

    def contextMenuEvent(self,event):
        if self.tool=="pan" and not self.selected_ids and self.issue_point is None:return super().contextMenuEvent(event)
        menu=QMenu(self)
        if self.issue_point is not None:menu.addAction("Bỏ đánh dấu kiểm tra · Esc",self.clear_issue)
        menu.addAction("Thuộc tính vùng…",lambda:self.operation_requested.emit("properties",None))
        menu.addAction("Sửa tọa độ nút…",lambda:self.operation_requested.emit("node_position",None)).setEnabled(self._node is not None)
        if self.tool=="nodes":
            menu.addAction("Nút cong / nút góc · C",self.curve_node)
            menu.addAction("Thêm nút tại đây",lambda:self.insert_node(self.to_source(event.pos(),True)))
        if self._drawing:menu.addAction("Kết thúc nét · Enter",self.finish_drawing)
        menu.addAction("Xóa nút / vùng · Delete",self.remove_node)
        menu.addAction("Vừa mẫu",lambda:self.fit())
        menu.exec(event.globalPos())

    def focus_issue(self,issue):
        self.issue_point=(issue.x_mm,issue.y_mm)
        self.issue_changed.emit(True)
        if self.artwork:
            self.zoom=max(2,self.zoom);self.pan=QPointF();g=self.view_geometry()
            point=QPointF(g["left"]+(g["width"]/2+issue.x_mm)*g["scale"],
                          g["top"]+(g["height"]/2+issue.y_mm)*g["scale"])
            self.pan=g["area"].center()-point
            self.zoom_changed.emit(self.zoom)
        self.update()

    def clear_issue(self):
        self.issue_point=None;self.issue_changed.emit(False);self.update()

    def _path(self,shape):
        key=id(shape)
        if key in self._shape_cache:return self._shape_cache[key][1]
        if len(self._shape_cache)>64:self._shape_cache.clear()
        path=QPainterPath();path.setFillRule(Qt.FillRule.OddEvenFill)
        for polygon in polygons(shape):
            for ring in [polygon.exterior,*polygon.interiors]:
                coords=list(ring.coords);path.moveTo(*coords[0])
                for point in coords[1:]:path.lineTo(*point)
                path.closeSubpath()
        self._shape_cache[key]=(shape,path)
        return path

    def paintEvent(self,event):
        if not self.artwork or self.plan is not None:super().paintEvent(event)
        else:
            p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing);p.fillRect(self.rect(),QColor("#eef0ea"));g=self.view_geometry()
            target=QRectF(g["left"],g["top"],g["width"]*g["scale"],g["height"]*g["scale"]);p.fillRect(target,QColor(self.artwork.design_info.get('fabric_color',"#fcfbf5")))
            if self.show_grid:self._draw_grid(p,target,g["scale"])
            if self.artwork.geometry_edited:
                factor=g["width"]/self.artwork.image.width*g["scale"];p.save();p.translate(g["left"],g["top"]);p.scale(factor,factor)
                colors={l.id:l.color for l in self.edit_layers if l.enabled}
                p.setPen(Qt.PenStyle.NoPen)
                for layer in self.edit_layers:
                    if not layer.enabled:continue
                    p.setBrush(QColor(colors[layer.id]))
                    for r in self.artwork.regions:
                        if r.layer_id==layer.id:p.drawPath(self._path(r.geometry_px))
                p.restore()
            elif not self.original.isNull():p.drawPixmap(target,self.original,QRectF(self.original.rect()))
            p.setPen(QColor("#53684f"));p.setFont(QFont("Segoe UI",9));p.drawText(QRectF(20,12,self.width()-40,24),Qt.AlignmentFlag.AlignCenter,"Đang tạo đường mũi…" if self.pending else "Hình học vùng · chưa có đường mũi")
            p.end()
        if not self.artwork:return
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing);g=self.view_geometry()
        if g["compare"]:p.end();return
        factor=g["width"]/self.artwork.image.width*g["scale"]
        for r in self.artwork.regions:
            if r.id not in self.selected_ids:continue
            display=self._ghosts.get(r.id,self._ghost if self._ghost and self._ghost.id==r.id else r)
            p.save();p.translate(g["left"],g["top"]);p.scale(factor,factor)
            pen=QPen(QColor("#087e97"),1.8);pen.setCosmetic(True);p.setPen(pen);p.setBrush(QColor(8,126,151,24));p.drawPath(self._path(display.geometry_px));p.restore()
            for name,color,point in (("Vào","#168c57",display.entry_px),("Ra","#bf5637",display.exit_px)):
                if point:
                    pos=self.to_screen(point);p.setPen(QPen(QColor("white"),2));p.setBrush(QColor(color));p.drawEllipse(pos,5,5);p.setPen(QColor(color));p.drawText(pos+QPointF(8,-8),name)
        region=self._ghost or self.current_region()
        try:
            if region and self.tool=="nodes":
                nodes=self._nodes or self._ensure_nodes()
                for ring_index,ring in enumerate(nodes):
                    for index,node in enumerate(ring):
                        pos=self.to_screen(node[:2]);active=self._node is not None and self._node[1:3]==(ring_index,index)
                        if active:
                            for k in (2,4):
                                h=self.to_screen(node[k:k+2]);p.setPen(QPen(QColor("#789eaa"),1));p.drawLine(pos,h);p.setBrush(QColor("white"));p.drawEllipse(h,3,3)
                        p.setPen(QPen(QColor("#087e97"),1));p.setBrush(QColor("#087e97" if active else "white"));p.drawRect(QRectF(pos.x()-3,pos.y()-3,6,6))
            if region and region.satin_rails and self.tool in ("satin","rung"):
                for rail,color in zip(region.satin_rails,("#057b95","#c57928")):
                    p.setPen(QPen(QColor(color),2));points=[self.to_screen(point) for point in rail]
                    for a,b in zip(points,points[1:]):p.drawLine(a,b)
                    for pos in points:p.setBrush(QColor("white"));p.drawEllipse(pos,3.5,3.5)
                p.setPen(QPen(QColor("#8a6875"),1,Qt.PenStyle.DashLine))
                for rung in region.satin_rungs:
                    p.drawLine(self.to_screen(rung[0]),self.to_screen(rung[1]))
        except DigitizeError:pass
        if self._drawing:
            p.setPen(QPen(QColor("#087e97"),1.5,Qt.PenStyle.DashLine));points=[*self._drawing,*([self._hover] if self._hover else [])]
            for a,b in zip(points,points[1:]):p.drawLine(self.to_screen(a),self.to_screen(b))
            for point in self._drawing:p.setBrush(QColor("white"));p.drawEllipse(self.to_screen(point),4,4)
        if self.issue_point:
            x=(self.issue_point[0]+g["width"]/2)*g["scale"]+g["left"];y=(self.issue_point[1]+g["height"]/2)*g["scale"]+g["top"]
            p.setPen(QPen(QColor("#c2412d"),2));p.setBrush(Qt.BrushStyle.NoBrush);p.drawEllipse(QPointF(x,y),12,12)
        p.end()
