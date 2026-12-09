"""Check updates in the background; let the user choose when to install."""
from __future__ import annotations
import json,logging,sys,os
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject,QThreadPool,QTimer,Signal,QUrl,Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication,QDialog,QVBoxLayout,QHBoxLayout,QPlainTextEdit,QProgressBar,QCheckBox

from . import APP_TITLE,__version__
from . import updater
from .widgets import label,button


class UpdateController(QObject):
    changed=Signal()

    def __init__(self,window):
        super().__init__(window)
        self.window=window;self.release=None;self.pending=None;self.pending_version=''
        self.message='Chưa kiểm tra phiên bản mới.'
        self.percent=0;self.busy=False;self.token=0;self.cancel=Event();self.tasks={}
        self.dialog=None;self.prompt=None;self.restart=False;self.restart_after_download=False
        self.install_on_close=False;self.closing=False;self.task_kind='';self.announce_check=False
        self.notified_versions=set()
        self.automatic=updater.load_preferences()['automatic']
        self.root=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) and os.environ.get('DTEMB_NO_UPDATE')!='1' else None
        self.notice_timer=QTimer(self);self.notice_timer.setSingleShot(True);self.notice_timer.timeout.connect(self.notify_available)
        if self.root:
            job=updater.pending_job(self.root)
            if job:
                data=json.loads(job.read_text(encoding='utf-8-sig'))
                if data['phase']=='installed':
                    try:updater.launch_installer(job,finalize=True)
                    except OSError:logging.exception('Update cleanup could not start')
                else:
                    self.pending=job;self.pending_version=data['version']
                    self.message='Đã có bản mới tải sẵn. Chọn Cập nhật ngay khi bạn sẵn sàng.'
            QTimer.singleShot(2000,self.start_automatic)
        self.timer=QTimer(self);self.timer.setInterval(6*60*60*1000);self.timer.timeout.connect(self.start_automatic)
        if self.root:self.timer.start()

    @property
    def available_version(self):
        return self.pending_version if self.pending else self.release.version if self.release else ''

    def set_automatic(self,enabled):
        self.automatic=bool(enabled);updater.save_preferences(self.automatic)
        if not self.automatic:self.notice_timer.stop()

    def start_automatic(self):
        if not self.automatic or self.closing or self.busy:return
        if self.pending:self.notice_timer.start(0)
        else:self.check(announce=True)

    def check(self,announce=False):
        if self.busy or self.closing:return
        self.announce_check=bool(announce)
        self.run(lambda progress:updater.check_latest(),'Đang kiểm tra phiên bản mới…','check')

    def notify_available(self):
        version=self.available_version
        if self.closing or not self.root or not self.automatic or not version or version in self.notified_versions:return
        if self.dialog and self.dialog.isVisible():
            self.notified_versions.add(version);return
        # Do not interrupt an export, file picker, save dialog, or a minimized app.
        if self.window.exporting or not self.window.isVisible() or self.window.isMinimized() or QApplication.activeModalWidget():
            self.notice_timer.start(1000);return
        self.notified_versions.add(version)
        self.prompt=UpdatePrompt(self,version,self.window)
        self.prompt.open()

    def download(self):
        if self.busy or not self.release or self.closing:return
        if not self.root:
            self.message='Bản mã nguồn dùng Git để cập nhật. Hãy dùng bản portable để cập nhật trong app.'
            self.changed.emit();return
        release=self.release;cancel=self.cancel=Event()
        self.run(lambda progress:updater.download_and_stage(release,self.root,cancel=cancel,progress=progress),
                 'Đang chuẩn bị tải bản mới…','download')

    def update_now(self):
        if self.busy or self.closing:return
        self.install_on_close=True
        if self.pending:self.restart_now();return
        if not self.release:return
        self.restart_after_download=True
        self.download();self.show()

    def defer_update(self):
        if self.available_version:self.notified_versions.add(self.available_version)
        self.restart=False;self.restart_after_download=False;self.install_on_close=False
        self.cancel.set();self.notice_timer.stop()
        self.message='Đã chọn cập nhật sau. Bạn có thể tiếp tục làm việc; app sẽ nhắc khi mở lại.'
        if self.dialog:self.dialog.hide()
        self.changed.emit()

    def run(self,work,message,kind):
        from .ui import Task
        self.token+=1;token=self.token;self.busy=True;self.percent=0;self.message=message;self.task_kind=kind
        task=Task(token,work);self.tasks[token]=task
        task.signals.done.connect(lambda tok,result:self.done(tok,result,kind))
        task.signals.error.connect(self.failed);task.signals.cancelled.connect(self.cancelled)
        task.signals.progress.connect(self.progress);task.signals.finished.connect(lambda tok:self.tasks.pop(tok,None))
        QThreadPool.globalInstance().start(task);self.changed.emit()

    def done(self,token,result,kind):
        if token!=self.token:return
        self.busy=False;self.percent=100
        if self.closing:return
        if kind=='check':
            self.release=result
            self.message='Bạn đang dùng phiên bản mới nhất.' if result is None else 'Đã có DTEmb '+result.version+'.'
            if result and self.announce_check:self.notice_timer.start(0)
        else:
            self.pending=result;self.pending_version=self.release.version
            self.message='Bản mới đã sẵn sàng. App sẽ hỏi lưu mẫu trước khi khởi động lại.'
            if self.restart_after_download:
                self.restart_after_download=False;QTimer.singleShot(0,self.restart_now)
        self.changed.emit()

    def failed(self,token,message):
        if token!=self.token:return
        self.busy=False;self.restart_after_download=False
        if self.closing:return
        self.message='Chưa cập nhật được: '+message
        logging.info('Update check/download failed: %s',message);self.changed.emit()

    def cancelled(self,token):
        if token==self.token:
            self.busy=False;self.restart_after_download=False
            if self.install_on_close:self.message='Đã hủy tải cập nhật.'
            self.install_on_close=False;self.changed.emit()

    def progress(self,token,value,message):
        if token==self.token and not self.closing:self.percent=value;self.message=message;self.changed.emit()

    def show(self):
        if self.closing:return
        if self.dialog is None:self.dialog=UpdateDialog(self,self.window)
        self.dialog.refresh();self.dialog.show();self.dialog.raise_();self.dialog.activateWindow()
        if self.release is None and not self.pending and not self.busy:self.check()

    def restart_now(self):
        if not self.pending or self.closing:return
        if self.window.exporting:
            self.message='Bản mới đã tải xong. Hãy chờ xuất file hoàn tất rồi chọn Cập nhật ngay.'
            self.show();self.changed.emit();return
        self.restart=True;self.install_on_close=True
        if self.dialog:self.dialog.hide()
        if not self.window.close() and not self.restart:
            self.message='Bản mới đã tải xong. Chọn Cập nhật ngay sau khi bạn lưu mẫu.'
            self.changed.emit()

    def on_close(self):
        self.closing=True;self.cancel.set();self.timer.stop();self.notice_timer.stop()
        if self.pending and self.install_on_close:updater.launch_installer(self.pending,restart=self.restart)
        self.restart=False


class UpdatePrompt(QDialog):
    def __init__(self,controller,version,parent):
        super().__init__(parent)
        self.setWindowTitle('Có bản cập nhật mới');self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(510,330)
        layout=QVBoxLayout(self);layout.setContentsMargins(24,24,24,24);layout.setSpacing(14)
        layout.addWidget(label('DTEmb '+version+' đã sẵn sàng','heading',True))
        layout.addWidget(label('Phiên bản đang dùng: '+__version__,'muted'))
        layout.addWidget(label('Cập nhật ngay sẽ tải bản mới và khởi động lại app. Nếu mẫu chưa lưu, bạn sẽ được hỏi trước khi đóng.','',True))
        if controller.release and controller.release.notes:
            notes=QPlainTextEdit();notes.setReadOnly(True);notes.setPlainText(controller.release.notes)
            notes.setAccessibleName('Nội dung phiên bản mới');layout.addWidget(notes,1)
        else:layout.addStretch(1)
        actions=QHBoxLayout();actions.addStretch()
        self.later=button('Cập nhật sau',self.reject)
        self.now=button('Cập nhật ngay',self.accept,kind='primary')
        self.now.setAutoDefault(False);self.later.setDefault(True)
        actions.addWidget(self.later);actions.addWidget(self.now);layout.addLayout(actions)
        self.accepted.connect(controller.update_now);self.rejected.connect(controller.defer_update)
        self.later.setFocus()


class UpdateDialog(QDialog):
    def __init__(self,controller,parent):
        super().__init__(parent);self.controller=controller;self.setWindowTitle('Cập nhật DTEmb');self.resize(590,480)
        root=QVBoxLayout(self);root.setContentsMargins(24,22,24,22);root.setSpacing(12)
        root.addWidget(label(APP_TITLE,'heading'))
        root.addWidget(label('App chỉ tải và cài khi bạn chọn Cập nhật ngay. Cập nhật sau giữ nguyên phiên làm việc hiện tại.','muted',True))
        self.status=label('','muted',True);root.addWidget(self.status)
        self.notes=QPlainTextEdit();self.notes.setReadOnly(True);self.notes.setAccessibleName('Nội dung bản cập nhật');root.addWidget(self.notes,1)
        self.progress=QProgressBar();root.addWidget(self.progress)
        self.automatic=QCheckBox('Tự kiểm tra bản mới khi mở app');self.automatic.setChecked(controller.automatic)
        self.automatic.toggled.connect(controller.set_automatic);root.addWidget(self.automatic)
        row=QHBoxLayout();self.check=button('Kiểm tra lại',controller.check)
        self.now=button('Cập nhật ngay',controller.update_now,kind='primary')
        row.addWidget(self.check);row.addStretch();row.addWidget(button('Cập nhật sau',controller.defer_update));row.addWidget(self.now)
        root.addLayout(row);row=QHBoxLayout()
        row.addWidget(button('Xem trên GitHub',lambda:QDesktopServices.openUrl(QUrl('https://github.com/'+updater.REPOSITORY+'/releases'))))
        self.cancel_button=button('Hủy tải',controller.cancel.set);row.addWidget(self.cancel_button)
        row.addStretch();row.addWidget(button('Đóng',self.reject));root.addLayout(row)
        controller.changed.connect(self.refresh)

    def reject(self):
        if self.controller.restart_after_download:self.controller.defer_update()
        super().reject()

    def refresh(self):
        c=self.controller;self.status.setText(c.message);self.progress.setValue(c.percent);self.progress.setVisible(c.busy)
        self.check.setEnabled(not c.busy)
        self.now.setEnabled(bool(c.release or c.pending) and not c.busy and not c.window.exporting)
        self.cancel_button.setVisible(c.busy and c.task_kind=='download')
        self.notes.setPlainText(c.release.notes if c.release else 'Các bản ổn định được phát hành tại github.com/'+updater.REPOSITORY)
