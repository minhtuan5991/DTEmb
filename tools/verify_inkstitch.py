"""Create original vector examples and inspect the actual Qt editor/export plan."""
import json
import os
from pathlib import Path
import sys
import time

os.environ["QT_QPA_PLATFORM"]="offscreen"
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from muitheu import __version__
from muitheu.export import export_bundle
from muitheu.project import save_project
from muitheu.theme import configure_app
from muitheu.ui import MainWindow


def make_examples():
    folder=ROOT/"examples/import"; folder.mkdir(parents=True,exist_ok=True)
    svg=folder/"Mang_vector.svg"
    svg.write_text('''<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkstitch="http://inkstitch.org/namespace" width="60mm" height="40mm" viewBox="0 0 60 40">
<path id="green-ring" fill="#285b4b" fill-rule="evenodd" inkstitch:angle="0" d="M0 0H28V40H0Z M8 8V32H20V8Z"/>
<rect id="white-island" x="10" y="17" width="8" height="6" fill="#ffffff"/>
<rect id="orange" x="36" width="24" height="40" fill="#eb9b38" inkstitch:angle="-30"/>
<rect id="green-cap" x="36" width="24" height="7" fill="#285b4b" inkstitch:angle="60"/>
</svg>''',encoding="utf-8")
    pdf=folder/"Mang_vector.pdf"
    c=Canvas(str(pdf),pagesize=(60*mm,40*mm));c.setTitle("Mũi Thêu / mảng vector thử nghiệm")
    c.setFillColorRGB(40/255,91/255,75/255)
    p=c.beginPath();p.rect(0,0,28*mm,40*mm);p.rect(8*mm,8*mm,12*mm,24*mm)
    c.drawPath(p,stroke=0,fill=1,fillMode=0)
    c.setFillColorRGB(1,1,1);c.rect(10*mm,17*mm,8*mm,6*mm,stroke=0,fill=1)
    c.setFillColorRGB(235/255,155/255,56/255);c.rect(36*mm,0,24*mm,40*mm,stroke=0,fill=1)
    c.setFillColorRGB(40/255,91/255,75/255);c.rect(36*mm,33*mm,24*mm,7*mm,stroke=0,fill=1);c.save()
    return svg,pdf


def main():
    source,_=make_examples()
    app=QApplication([]);configure_app(app)
    window=MainWindow(source,demo=False);window.resize(1440,900);window.show()
    deadline=time.monotonic()+100
    while not window.export_button.isEnabled() and time.monotonic()<deadline:
        app.processEvents();time.sleep(.02)
    if not window.export_button.isEnabled():raise RuntimeError(window.message.text())
    art,plan=window.artwork,window.plan
    assert plan.settings.engine=="inkstitch" and plan.settings.width_mm==60
    assert len(plan.layers)==3 and not window.colors_spin.isEnabled()
    docs=ROOT/"docs"
    for width,height in ((1440,900),(1024,720)):
        window.resize(width,height);app.processEvents()
        window.grab().save(str(docs/f"giao-dien-{__version__}-{width}.png"))
        assert all(not b.visibleRegion().isEmpty() for b in window.view_buttons.values())
    window.resize(1440,900);app.processEvents()
    parent=window.tree.topLevelItem(0);parent.setExpanded(True)
    window.tree.setCurrentItem(parent.child(0));app.processEvents()
    window.grab().save(str(docs/f"goc-vung-{__version__}.png"))
    out=ROOT/"examples/inkstitch";out.mkdir(parents=True,exist_ok=True)
    save_project(out/"Mang_vector.muitheu",art,window.settings(),window.layers)
    files=export_bundle(plan,out/"output",formats=("dst","pes","exp","jef","vp3"),overwrite=True)
    report={"version":__version__,"engine":plan.engine_info,"stitches":plan.stitch_count,
            "jumps":plan.jump_count,"colors":len(plan.layers),"regions":len(art.regions),
            "dimensions_mm":[plan.settings.width_mm,art.height_mm(plan.settings.width_mm)],
            "files":[str(p.relative_to(ROOT)) for p in files]}
    (docs/f"inkstitch-{__version__}.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False),flush=True)
    window.dirty=False;window.close()


if __name__=="__main__":main()
