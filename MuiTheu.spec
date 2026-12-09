# Build with: .venv/Scripts/python.exe -m PyInstaller MuiTheu.spec --noconfirm
a = Analysis(
    ['run_app.py'], pathex=[], binaries=[],
    datas=[('muitheu/assets', 'muitheu/assets'), ('muitheu/vendor/zigzag', 'muitheu/vendor/zigzag'),
           ('muitheu/vendor/inkstitch', 'muitheu/vendor/inkstitch')],
    hiddenimports=['PySide6.QtSvg'],
    excludes=['PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
              'PySide6.QtWebEngineQuick', 'PySide6.QtQuick', 'PySide6.QtQml',
              'PySide6.QtMultimedia', 'PySide6.QtPdf', 'tkinter', 'matplotlib', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='DTEmb',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, disable_windowed_traceback=False, icon='muitheu/assets/app.ico')
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='DTEmb')
