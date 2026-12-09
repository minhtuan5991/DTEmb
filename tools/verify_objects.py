"""Original object-editing fixture, real Qt screenshots and five-format readback."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))

from PIL import Image,ImageDraw
from PySide6.QtWidgets import QApplication
from shapely.geometry import box
from muitheu import __version__
from muitheu.models import Artwork,Layer,Region,RegionStyle,Settings
from muitheu.object_ops import satin_geometry,polygons
from muitheu.project import save_project
from muitheu.export import export_bundle
from muitheu.theme import configure_app
from muitheu.ui import MainWindow


def make_example():
    layers=[Layer("green","#285b4b","Xanh rêu"),Layer("gold","#eb9b38","Vàng mật"),
            Layer("cream","#fff0d3","Kem"),Layer("dark","#3b2824","Nâu đậm")]
    rails=[[(35,330),(250,320),(465,335)],[(35,352),(250,345),(465,358)]]
    regions=[Region("ring","green",box(30,30,230,300).difference(box(95,100,165,230)),angle_deg=20,
                    style=RegionStyle(row_spacing_mm=.38,underlay_mode="edge_tatami",overlap_mm=.2,
                                      compensation_left_mm=.1,compensation_right_mm=.15),entry_px=(30,30),exit_px=(230,300)),
             Region("panel","gold",box(230,30,470,300),angle_deg=-25,
                    style=RegionStyle(row_spacing_mm=.42,underlay_mode="double_tatami",underlay_spacing_mm=1.5)),
             Region("island","cream",box(112,145,148,180),angle_deg=90,style=RegionStyle(underlay_mode="none")),
             Region("column","dark",satin_geometry(rails),stitch_type="satin",satin_rails=rails,
                    satin_rungs=[[(250,320),(250,345)]],style=RegionStyle(satin_spacing_mm=.35,
                         underlay_mode="edge_zigzag",compensation_left_mm=.1,compensation_right_mm=.15))]
    image=Image.new("RGBA",(500,400));draw=ImageDraw.Draw(image)
    for layer in layers:
        for r in regions:
            if r.layer_id!=layer.id:continue
            for polygon in polygons(r.geometry_px):
                draw.polygon(list(polygon.exterior.coords),fill=layer.color)
                for ring in polygon.interiors:draw.polygon(list(ring.coords),fill=(0,0,0,0))
    artwork=Artwork(None,"Vùng, lót và cột Satin",image,image.size,(0,0,500,400),layers,regions,
                    routing_version=2,geometry_edited=True)
    settings=Settings(width_mm=100,colors=4,engine="inkstitch",hoop_width_mm=130,hoop_height_mm=180,
                      connector_policy="short",lock_stitches=True,trim_jumps=True,optimize_connections=True)
    folder=ROOT/"examples/objects";folder.mkdir(parents=True,exist_ok=True)
    source=folder/"Chinh_vung_va_Satin.muitheu";save_project(source,artwork,settings,layers)
    return source


def main():
    source=make_example();app=QApplication([]);configure_app(app)
    window=MainWindow(source,demo=False);window.resize(1440,900);window.show()
    deadline=time.monotonic()+180
    while window.plan is None and time.monotonic()<deadline:
        app.processEvents();time.sleep(.02)
    if window.plan is None:raise RuntimeError(window.message.text())
    plan=window.plan;assert plan.engine_info["object_properties"]
    assert {c.phase for c in plan.commands if c.kind=="stitch"}>={"fill","satin","underlay","travel"}
    window.canvas.set_selection(["ring"]);window.editor_select_regions(["ring"])
    window.edit_tool_combo.setCurrentIndex(window.edit_tool_combo.findData("select"));app.processEvents()
    docs=ROOT/"docs"
    for width,height in ((1440,900),(1024,740)):
        window.resize(width,height);app.processEvents()
        assert window.canvas.width()>=360
        window.grab().save(str(docs/f"objects-{__version__}-{width}.png"))
    window.resize(1440,900);app.processEvents();window.show_object_properties();app.processEvents()
    for index in range(window.properties_dialog.tabs.count()):
        window.properties_dialog.tabs.setCurrentIndex(index);app.processEvents()
        window.properties_dialog.grab().save(str(docs/f"object-properties-{__version__}-{index}.png"))
    window.properties_dialog.hide();window.canvas.set_selection(["column"]);window.editor_select_regions(["column"])
    window.edit_tool_combo.setCurrentIndex(window.edit_tool_combo.findData("satin"));app.processEvents()
    window.grab().save(str(docs/f"manual-satin-{__version__}.png"))
    window.show_preflight();app.processEvents();window.preflight_dialog.grab().save(str(docs/f"preflight-{__version__}.png"))
    files=export_bundle(plan,ROOT/"examples/objects/output",formats=("dst","pes","exp","jef","vp3"),overwrite=True)
    report=json.loads(next(p for p in files if p.name.endswith("_report.json")).read_text(encoding="utf-8"))
    assert all(value["coordinates_match"] for value in report["readback"].values()) and len(report["readback"])==5
    receipt={"version":__version__,"stitches":plan.stitch_count,"jumps":plan.jump_count,
             "color_changes":plan.color_changes,"engine":plan.engine_info,
             "preflight":report["preflight"],"readback":report["readback"]}
    (docs/f"objects-{__version__}.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"stitches":plan.stitch_count,"jumps":plan.jump_count,"issues":len(plan.preflight),"ready":True}),flush=True)
    window.dirty=False;window.close()


if __name__=="__main__":main()
