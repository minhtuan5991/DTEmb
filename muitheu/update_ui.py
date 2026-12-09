"""Background update checks/downloads; installation waits for a normal app exit."""
from __future__ import annotations
import json,logging,sys,os
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject,QThreadPool,QTimer,Signal
from PySide6.QtGui import QDesktopServices,QAction
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QPlainTextEdit,QProgressBar,QCheckBox

from . import APP_TITLE,__version__
from . import updater
from .widgets import label,button


class UpdateController(QObject):
    changed=Signal()
    def __init__(self,window):
        super().__init__(window);self.window=window;self.release=None;self.pending=None;self.message='Chưa kiểm tra phiên bản mới.'
        self.percent=0;self.busy=False;self.token=0;self.cancel=Event();self.tasks={};self.dialog=None;self.restart=False
        self.automatic=updater.load_preferences()['automatic']
        self.root=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) and os.environ.get('DTEMB_NO_UPDATE')!='1' else None
        if self.root:
            job=updater.pending_job(self.root)
            if job:
                data=json.loads(job.read_text(encoding='utf-8-sig'))
                if data['phase']=='installed':
                    try:updater.launch_installer(job,finalize=True)
                    except OSError:logging.exception('Update cleanup could not start')
                else:self.pending=job;self.message='Bản mới đã tải xong; sẽ cài khi đóng DTEmb.'
            QTimer.singleShot(6000,self.start_automatic)
        self.timer=QTimer(self);self.timer.setInterval(6*60*60*1000);self.timer.timeout.connect(self.start_automatic)
        if self.root:self.timer.start()

    def set_automatic(self,enabled):
        self.automatic=bool(enabled);updater.save_preferences(self.automatic)

    def start_automatic(self):
        if self.automatic and not self.pending and not self.busy:self.check()

    def check(self):
        if self.busy:return
        self.run(lambda progress:updater.check_latest(),'Đang kiểm tra GitHub Releases…','check')

    def download(self):
        if self.busy or not self.release:return
        if not self.root:self.message='Bản mã nguồn dùng Git để cập nhật. Bộ portable mới có cập nhật tự động.';self.changed.emit();return
        release=self.release;cancel=self.cancel=Event()
        self.run(lambda progress:updater.download_and_stage(release,self.root,cancel=cancel,progress=progress),
                 'Đang chuẩn bị tải bản mới…','download')

    def run(self,work,message,kind):
        from .ui import Task
        self.token+=1;token=self.token;self.busy=True;self.percent=0;self.message=message
        task=Task(token,work);self.tasks[token]=task
        task.signals.done.connect(lambda tok,result:self.done(tok,result,kind))
        task.signals.error.connect(self.failed);task.signals.cancelled.connect(self.cancelled)
        task.signals.progress.connect(self.progress);task.signals.finished.connect(lambda tok:self.tasks.pop(tok,None))
        QThreadPool.globalInstance().start(task);self.changed.emit()

    def done(self,token,result,kind):
        if token!=self.token:return
        self.busy=False;self.percent=100
        if kind=='check':
            self.release=result
            self.message='Bạn đang dùng phiên bản mới nhất.' if result is None else 'Đã có DTEmb '+result.version+'.'
            if result and self.automatic and self.root:self.download()
        else:self.pending=result;self.message='Đã xác minh bản mới. App sẽ cập nhật khi đóng; có thể khởi động lại ngay.'
        self.changed.emit()

    def failed(self,token,message):
        if token!=self.token:return
        self.busy=False;self.message='Chưa cập nhật được: '+message
        logging.info('Update check/download failed: %s',message);self.changed.emit()

    def cancelled(self,token):
        if token==self.token:self.busy=False;self.message='Đã hủy tải cập nhật.';self.changed.emit()

    def progress(self,token,value,message):
        if token==self.token:self.percent=value;self.message=message;self.changed.emit()

    def show(self):
        if self.dialog is None:self.dialog=UpdateDialog(self,self.window)
        self.dialog.refresh();self.dialog.show();self.dialog.raise_();self.dialog.activateWindow()
        if self.release is None and not self.pending and not self.busy:self.check()

    def restart_now(self):
        if not self.pending or self.window.exporting:return
        self.restart=True
        if self.dialog:self.dialog.hide()
        self.window.close()  # Existing save/discard/cancel handling remains in charge.

    def on_close(self):
        self.cancel.set()
        if self.pending:
            updater.launch_installer(self.pending,restart=self.restart)
        self.restart=False


class UpdateDialog(QDialog):
    def __init__(self,controller,parent):
        super().__init__(parent);self.controller=controller;self.setWindowTitle('Cập nhật DTEmb');self.resize(590,480)
        root=QVBoxLayout(self);root.setContentsMargins(24,22,24,22);root.setSpacing(12)
        root.addWidget(label(APP_TITLE,'heading'))
        root.addWidget(label('Bản mới được tải từ GitHub Releases và kiểm tra SHA-256 trước khi cài. Mẫu đang sửa vẫn được xử lý lưu khi đóng app.','muted',True))
        self.status=label('','muted',True);root.addWidget(self.status)
        self.notes=QPlainTextEdit();self.notes.setReadOnly(True);self.notes.setAccessibleName('Nội dung bản cập nhật');root.addWidget(self.notes,1)
        self.progress=QProgressBar();root.addWidget(self.progress)
        self.automatic=QCheckBox('Tự kiểm tra, tải và cài bản mới khi đóng app');self.automatic.setChecked(controller.automatic)
        self.automatic.toggled.connect(controller.set_automatic);root.addWidget(self.automatic)
        row=QHBoxLayout();self.check=button('Kiểm tra lại',controller.check);self.download=button('Tải bản mới',controller.download)
        self.restart=button('Cập nhật & khởi động lại',controller.restart_now,kind='primary')
        for item in (self.check,self.download,self.restart):row.addWidget(item)
        root.addLayout(row);row=QHBoxLayout();row.addWidget(button('Xem trên GitHub',lambda:QDesktopServices.openUrl(QUrl('https://github.com/'+updater.REPOSITORY+'/releases'))))
        self.cancel_button=button('Hủy tải',controller.cancel.set);row.addWidget(self.cancel_button);row.addStretch();row.addWidget(button('Đóng',self.hide));root.addLayout(row)
        controller.changed.connect(self.refresh)

    def refresh(self):
        c=self.controller;self.status.setText(c.message);self.progress.setValue(c.percent);self.progress.setVisible(c.busy)
        self.check.setEnabled(not c.busy);self.download.setEnabled(c.release is not None and not c.busy and not c.pending)
        self.restart.setEnabled(bool(c.pending) and not c.window.exporting);self.cancel_button.setVisible(c.busy)
        self.notes.setPlainText(c.release.notes if c.release else 'Các bản ổn định được phát hành tại github.com/'+updater.REPOSITORY)
