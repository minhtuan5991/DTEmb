import json
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QMainWindow

from muitheu import updater,__version__
from muitheu.update_ui import UpdateController


@pytest.fixture
def controller(qtbot,tmp_path,monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'AppData'))
    class Window(QMainWindow):
        exporting=False
        allow_close=False
        def closeEvent(self,event):
            if self.allow_close:
                self.updates.on_close();event.accept()
            else:self.updates.restart=False;event.ignore()
    window=Window();qtbot.addWidget(window,before_close_func=lambda w:setattr(w,'allow_close',True))
    c=UpdateController(window);window.updates=c;c.root=tmp_path/'DTEmb';c.root.mkdir()
    c.calls=[];monkeypatch.setattr(updater,'launch_installer',lambda *a,**kw:c.calls.append((a,kw)))
    window.show()
    return c


def offer(controller,qtbot,monkeypatch):
    release=updater.UpdateRelease('0.9.0','https://github.com/'+updater.REPOSITORY+'/app.zip','a'*64,100,'Cải thiện đường kim.','')
    monkeypatch.setattr(updater,'check_latest',lambda:release)
    controller.start_automatic()
    qtbot.waitUntil(lambda:controller.prompt is not None and controller.prompt.isVisible(),timeout=5000)
    return release


@pytest.mark.parametrize('dismiss',['later','escape','close'])
def test_startup_prompt_later_never_downloads_or_installs_and_does_not_repeat(controller,qtbot,monkeypatch,dismiss):
    def forbidden(*a,**kw):raise AssertionError('Later must not download')
    monkeypatch.setattr(updater,'download_and_stage',forbidden)
    offer(controller,qtbot,monkeypatch);prompt=controller.prompt
    assert prompt.now.text()=='Cập nhật ngay' and prompt.later.text()=='Cập nhật sau'
    assert prompt.later.isDefault()
    if dismiss=='later':qtbot.mouseClick(prompt.later,Qt.MouseButton.LeftButton)
    elif dismiss=='escape':qtbot.keyClick(prompt,Qt.Key.Key_Escape)
    else:prompt.close()
    assert not prompt.isVisible() and not controller.install_on_close
    controller.start_automatic();qtbot.waitUntil(lambda:not controller.busy,timeout=5000);qtbot.wait(50)
    assert not prompt.isVisible() and controller.pending is None
    controller.on_close();assert not controller.calls


def test_update_now_downloads_then_respects_save_cancel_before_restart(controller,qtbot,monkeypatch,tmp_path):
    downloaded=[];job=tmp_path/'job.json'
    monkeypatch.setattr(updater,'download_and_stage',lambda *a,**kw:downloaded.append(a[0].version) or job)
    offer(controller,qtbot,monkeypatch)
    qtbot.mouseClick(controller.prompt.now,Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda:controller.pending==job and not controller.busy,timeout=5000)
    qtbot.wait(30)
    assert downloaded==['0.9.0'] and controller.window.isVisible()
    assert not controller.calls and not controller.closing and not controller.restart
    controller.window.allow_close=True;controller.update_now()
    assert controller.calls==[((job,),{'restart':True})]


def test_later_after_download_race_keeps_staging_without_installing(controller,qtbot,monkeypatch,tmp_path):
    ready=Event();started=Event();job=tmp_path/'job.json'
    def download(*a,**kw):
        started.set();assert ready.wait(5);return job
    monkeypatch.setattr(updater,'download_and_stage',download)
    offer(controller,qtbot,monkeypatch)
    qtbot.mouseClick(controller.prompt.now,Qt.MouseButton.LeftButton)
    qtbot.waitUntil(started.is_set,timeout=5000)
    controller.defer_update();ready.set()
    qtbot.waitUntil(lambda:not controller.busy,timeout=5000);qtbot.wait(30)
    assert controller.pending==job and not controller.install_on_close
    controller.on_close();assert not controller.calls


@pytest.mark.parametrize('result',['current','offline'])
def test_no_update_or_offline_does_not_show_popup(controller,qtbot,monkeypatch,result):
    def check():
        if result=='offline':raise OSError('offline')
        return None
    monkeypatch.setattr(updater,'check_latest',check)
    controller.start_automatic();qtbot.waitUntil(lambda:not controller.busy,timeout=5000)
    assert controller.prompt is None and controller.window.isEnabled()


def test_waits_for_export_and_other_modal_before_prompt(controller,qtbot,monkeypatch):
    controller.window.exporting=True
    monkeypatch.setattr(updater,'check_latest',lambda:updater.UpdateRelease('0.9.0','url','a'*64,10,'',''))
    controller.start_automatic();qtbot.waitUntil(lambda:not controller.busy,timeout=5000)
    controller.notify_available();assert controller.prompt is None
    controller.window.exporting=False
    other=QDialog(controller.window);qtbot.addWidget(other);other.open()
    controller.notify_available();assert controller.prompt is None
    other.reject();controller.notify_available()
    assert controller.prompt.isVisible();controller.prompt.reject()


def test_ready_update_can_be_deferred_and_offered_in_next_session(controller,qtbot,monkeypatch,tmp_path):
    controller.pending=tmp_path/'job.json';controller.pending_version='0.9.0'
    controller.start_automatic();qtbot.waitUntil(lambda:controller.prompt is not None,timeout=5000)
    controller.prompt.reject();controller.on_close();assert not controller.calls
    # A new controller/session offers the same downloaded version again.
    window=QMainWindow();window.exporting=False;qtbot.addWidget(window);window.show()
    fresh=UpdateController(window);fresh.root=controller.root
    fresh.pending=controller.pending;fresh.pending_version='0.9.0'
    fresh.start_automatic();qtbot.waitUntil(lambda:fresh.prompt is not None,timeout=5000)
    assert fresh.prompt.isVisible();fresh.prompt.reject();fresh.on_close()


def test_disabled_auto_check_stays_opted_out_but_manual_check_works(controller,qtbot,monkeypatch):
    checked=[];monkeypatch.setattr(updater,'check_latest',lambda:checked.append(True) or None)
    controller.set_automatic(False);controller.start_automatic();qtbot.wait(30)
    assert not checked
    controller.show();qtbot.waitUntil(lambda:not controller.busy,timeout=5000)
    assert checked==[True] and controller.prompt is None


def test_closing_during_check_suppresses_late_notification(controller,qtbot,monkeypatch):
    finish=Event();started=Event()
    def check():
        started.set();assert finish.wait(5)
        return updater.UpdateRelease('0.9.0','url','a'*64,10,'','')
    monkeypatch.setattr(updater,'check_latest',check)
    controller.start_automatic();qtbot.waitUntil(started.is_set,timeout=5000)
    controller.on_close();finish.set();qtbot.waitUntil(lambda:not controller.busy,timeout=5000)
    assert controller.prompt is None and not controller.calls


def test_staged_old_or_equal_release_is_not_offered_as_downgrade(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'AppData'))
    root=tmp_path/'DTEmb';root.mkdir();stage=tmp_path/'stage';stage.mkdir()
    job=updater.update_home()/'job.json';job.parent.mkdir(parents=True)
    (updater.update_home()/'active-job.json').write_text(json.dumps({'job':str(job)}))
    for version in ('0.1.0',__version__):
        job.write_text(json.dumps({'install':str(root),'stage':str(stage),'version':version,'phase':'ready'}))
        assert updater.pending_job(root) is None
