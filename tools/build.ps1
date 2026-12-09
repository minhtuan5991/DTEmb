param([switch]$SkipDependencies)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$taskPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Không tạo được môi trường Python 3.12.' }
}
if (-not $SkipDependencies) {
    & $taskPython -m pip install -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw 'Cài thư viện thất bại.' }
}
& $taskPython tools\bootstrap_vendor.py
if ($LASTEXITCODE -ne 0) { throw 'Không chuẩn bị được runtime đã khóa phiên bản.' }
$engineBinary = Join-Path $projectRoot 'muitheu\vendor\zigzag\zigzag-cli.exe'
if (-not (Test-Path -LiteralPath $engineBinary)) { throw 'Thiếu ZigZag CLI đi kèm.' }
$engineHash = & $taskPython -c 'import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],"rb"),"sha256").hexdigest())' $engineBinary
if ($engineHash -ne 'ea61958aadcb8e56ee75616ee5dd2570484e0a8010c030afd1683d41692140bb') {
    throw 'ZigZag CLI không khớp SHA-256 của bản phát hành đã kiểm tra.'
}
$inkBinary = Join-Path $projectRoot 'muitheu\vendor\inkstitch\runtime\bin\inkstitch.exe'
if (-not (Test-Path -LiteralPath $inkBinary)) { throw 'Thiếu runtime Ink/Stitch đi kèm.' }
$inkHash = & $taskPython -c 'import hashlib,sys; print(hashlib.file_digest(open(sys.argv[1],"rb"),"sha256").hexdigest())' $inkBinary
if ($inkHash -ne '81cfcaae81598171b3889c28dd51322e510cf87a6ff81906af36e2ce5c0b3a8f') {
    throw 'Ink/Stitch không khớp SHA-256 đã kiểm tra.'
}
$env:PYINSTALLER_CONFIG_DIR = Join-Path $projectRoot '.runtime\pyinstaller-cache'
& $taskPython tools\make_icon.py
$taskVersion = & $taskPython -c 'from muitheu import __version__; print(__version__)'
if ($LASTEXITCODE -ne 0) { throw 'Không đọc được phiên bản app.' }
& $taskPython -m PyInstaller MuiTheu.spec --noconfirm --distpath dist
if ($LASTEXITCODE -ne 0) { throw 'Đóng gói thất bại.' }
& $taskPython tools\prepare_release.py
if ($LASTEXITCODE -ne 0) { throw 'Chuẩn bị tài liệu/giấy phép thất bại.' }
& $taskPython tools\package_release.py
if ($LASTEXITCODE -ne 0) { throw 'Tạo ZIP hoặc kiểm tra toàn vẹn thất bại.' }
