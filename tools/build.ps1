param([switch]$SkipDependencies)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$taskPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
function Runtime-Sha256([string]$path) {
    $stream=[IO.File]::OpenRead($path);$hash=[Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-','').ToLowerInvariant() }
    finally { $stream.Dispose();$hash.Dispose() }
}
if (-not (Test-Path -LiteralPath $taskPython)) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create the Python 3.12 environment.' }
}
if (-not $SkipDependencies) {
    & $taskPython -m pip install -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
& $taskPython tools\bootstrap_vendor.py
if ($LASTEXITCODE -ne 0) { throw 'Cannot prepare the pinned runtimes.' }
$engineBinary = Join-Path $projectRoot 'muitheu\vendor\zigzag\zigzag-cli.exe'
if (-not (Test-Path -LiteralPath $engineBinary)) { throw 'Bundled ZigZag CLI is missing.' }
$engineHash = Runtime-Sha256 $engineBinary
if ($engineHash -ne 'ea61958aadcb8e56ee75616ee5dd2570484e0a8010c030afd1683d41692140bb') {
    throw 'ZigZag CLI SHA-256 does not match the pinned release.'
}
$inkBinary = Join-Path $projectRoot 'muitheu\vendor\inkstitch\runtime\bin\inkstitch.exe'
if (-not (Test-Path -LiteralPath $inkBinary)) { throw 'Bundled Ink/Stitch runtime is missing.' }
$inkHash = Runtime-Sha256 $inkBinary
if ($inkHash -ne '81cfcaae81598171b3889c28dd51322e510cf87a6ff81906af36e2ce5c0b3a8f') {
    throw 'Ink/Stitch SHA-256 does not match the pinned release.'
}
$env:PYINSTALLER_CONFIG_DIR = Join-Path $projectRoot '.runtime\pyinstaller-cache'
& $taskPython tools\make_icon.py
$taskVersion = & $taskPython -c 'from muitheu import __version__; print(__version__)'
if ($LASTEXITCODE -ne 0) { throw 'Cannot read the application version.' }
& $taskPython -m PyInstaller MuiTheu.spec --noconfirm --distpath dist
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }
& $taskPython tools\prepare_release.py
if ($LASTEXITCODE -ne 0) { throw 'Source/license preparation failed.' }
& $taskPython tools\package_release.py
if ($LASTEXITCODE -ne 0) { throw 'ZIP creation or integrity check failed.' }
