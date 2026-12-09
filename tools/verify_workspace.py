"""Capture actual DTEmb workspace states for the interaction release."""
import json,os,sys,time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from PySide6.QtWidgets import QApplication
from muitheu import APP_TITLE,__version__
from muitheu.ui import MainWindow,ExportDialog
from muitheu.product_ui import LetteringDialog
from muitheu.theme import configure_app


def main():
    app=QApplication([]);configure_app(app)
    window=MainWindow(ROOT/'examples/productivity/Chu_theu_va_phoi_mau.muitheu',demo=False)
    window.show()
    def wait(condition):
        end=time.monotonic()+80
        while not condition() and time.monotonic()<end:app.processEvents();time.sleep(.02)
        assert condition()
    wait(lambda:window.plan is not None)
    assert window.windowTitle().startswith(APP_TITLE)
    for width,height in ((1440,900),(1024,740)):
        window.resize(width,height);app.processEvents();window.grab().save(str(ROOT/f'docs/workspace-{__version__}-{width}.png'))
    window.resize(1440,900);app.processEvents()
    issue=next((issue for issue in window.plan.preflight if issue.region_id),None)
    if issue is None:
        region=window.artwork.regions[0];factor=window.settings().width_mm/window.artwork.image.width
        issue=SimpleNamespace(region_id=region.id,x_mm=region.geometry_px.centroid.x*factor-window.settings().width_mm/2,
                              y_mm=region.geometry_px.centroid.y*factor-window.artwork.height_mm(window.settings().width_mm)/2,title='Vị trí kiểm tra')
    window.locate_issue(issue);app.processEvents();window.grab().save(str(ROOT/f'docs/issue-navigation-{__version__}.png'))
    window.canvas.clear_issue();window.canvas.fit();window.set_mode('stitches')
    dialog=LetteringDialog(window.artwork,window.settings(),window.artwork.design_info['lettering'][0],window)
    dialog.show();wait(lambda:dialog.apply_button.isEnabled());dialog.preview_label.selected=True;app.processEvents()
    dialog.grab().save(str(ROOT/f'docs/letter-placement-{__version__}.png'));dialog.reject();app.processEvents()
    dialog=ExportDialog(window.plan,window);dialog.show();app.processEvents()
    dialog.grab().save(str(ROOT/f'docs/export-folder-{__version__}.png'));dialog.reject();app.processEvents()
    old=window.canvas.plan
    window.angle_spin.setValue(window.angle_spin.value()+5);window.timer.stop();app.processEvents()
    assert window.canvas.plan is old and window.canvas.pending and window.canvas.stale and not window.export_button.isEnabled()
    window.grab().save(str(ROOT/f'docs/pending-preview-{__version__}.png'))
    window.dirty=False;window.close()
    (ROOT/f'docs/workspace-{__version__}.json').write_text(json.dumps({'version':__version__,'title':APP_TITLE,
         'layouts':[1440,1024],'issue_navigation':True,'preview_kept_while_pending':True,'export_disabled_while_pending':True,
         'letter_placement_preview':True},ensure_ascii=False,indent=2),encoding='utf-8')
    print('Workspace visual states checked',flush=True)


if __name__=='__main__':main()
