param([Parameter(Mandatory=$true)][string]$Job,[switch]$Finalize,[switch]$ValidateOnly)
$ErrorActionPreference='Stop'
$jobPath=[IO.Path]::GetFullPath($Job)
$jobFolder=Split-Path -Parent $jobPath
$data=Get-Content -LiteralPath $jobPath -Raw -Encoding UTF8 | ConvertFrom-Json
$id=[string]$data.id
if ($id -notmatch '^[a-f0-9]{32}$') { throw 'Invalid update identifier.' }
$install=[IO.Path]::GetFullPath([string]$data.install)
$parent=Split-Path -Parent $install
$stage=[IO.Path]::GetFullPath([string]$data.stage)
$backup=[IO.Path]::GetFullPath([string]$data.backup)
function Assert-Child([string]$path,[string]$base,[string]$leaf) {
    $absolute=[IO.Path]::GetFullPath($path)
    if ((Split-Path -Parent $absolute) -ine [IO.Path]::GetFullPath($base) -or (Split-Path -Leaf $absolute) -ine $leaf) { throw 'Update path is outside its expected parent.' }
    if ((Test-Path -LiteralPath $absolute) -and ((Get-Item -LiteralPath $absolute -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Update folder cannot be a link.' }
}
Assert-Child $install $parent 'DTEmb'
Assert-Child $stage $parent ('.DTEmb-stage-'+$id)
Assert-Child $backup $parent ('.DTEmb-backup-'+$id)
if ($ValidateOnly) { 'Update paths validated.'; exit }
function Save-State { $data | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $jobPath -Encoding UTF8 }
function File-Sha256([string]$path) {
    $stream=[IO.File]::OpenRead($path);$hash=[Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-','').ToLowerInvariant() }
    finally { $stream.Dispose();$hash.Dispose() }
}
try {
    if ($Finalize) {
        $health=Get-Content -LiteralPath (Join-Path $jobFolder 'healthy.json') -Raw | ConvertFrom-Json
        if ($data.phase -ne 'installed' -or $health.version -ne $data.version) { throw 'New version has not reported a healthy startup.' }
        Assert-Child $backup $parent ('.DTEmb-backup-'+$id)
        if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Recurse -Force }
        $data.phase='complete';Save-State;exit
    }
    $oldProcess=Get-Process -Id ([int]$data.pid) -ErrorAction SilentlyContinue
    if ($oldProcess -and $oldProcess.Path -ieq (Join-Path $install 'DTEmb.exe')) { Wait-Process -Id $oldProcess.Id -Timeout 240 -ErrorAction Stop }
    if ($data.phase -ne 'ready') { throw 'Update is not ready.' }
    Assert-Child $stage $parent ('.DTEmb-stage-'+$id)
    $newManifest=Get-Content -LiteralPath (Join-Path $stage 'installed-files.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($newManifest.version -ne $data.version) { throw 'Staged version does not match.' }
    foreach ($entry in $newManifest.files.PSObject.Properties) {
        $filePath=[IO.Path]::GetFullPath((Join-Path $stage $entry.Name))
        if (-not $filePath.StartsWith($stage+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) { throw 'Staged file is outside update folder.' }
        if ((File-Sha256 $filePath) -ne [string]$entry.Value) { throw ('Staged file SHA-256 changed: '+$entry.Name) }
    }
    $oldManifest=Get-Content -LiteralPath (Join-Path $install 'installed-files.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $owned=@{};foreach ($entry in $oldManifest.files.PSObject.Properties) { $owned[$entry.Name.ToLowerInvariant()]=[string]$entry.Value };$owned['installed-files.json']=''
    # User projects/exports placed alongside the app survive an update.
    foreach ($file in Get-ChildItem -LiteralPath $install -Recurse -Force) {
        if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'User links require a manual update.' }
        if ($file.PSIsContainer) { continue }
        $relative=$file.FullName.Substring($install.Length+1).Replace('\','/')
        if ($owned.ContainsKey($relative.ToLowerInvariant()) -and $owned[$relative.ToLowerInvariant()]) {
            $actual=File-Sha256 $file.FullName
            if ($actual -ne $owned[$relative.ToLowerInvariant()]) {
                $recovered=[IO.Path]::GetFullPath((Join-Path $jobFolder ('recovered/'+$relative)))
                if (-not $recovered.StartsWith($jobFolder+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) { throw 'Recovery path is invalid.' }
                New-Item -ItemType Directory -Path (Split-Path -Parent $recovered) -Force | Out-Null
                Copy-Item -LiteralPath $file.FullName -Destination $recovered
            }
        }
        if (-not $owned.ContainsKey($relative.ToLowerInvariant())) {
            $target=[IO.Path]::GetFullPath((Join-Path $stage $relative))
            if (-not $target.StartsWith($stage+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) { throw 'User file path is outside staging.' }
            if (Test-Path -LiteralPath $target) { throw ('User file conflicts with the new version: '+$relative) }
            New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
            Copy-Item -LiteralPath $file.FullName -Destination $target
        }
    }
    Assert-Child $install $parent 'DTEmb';Assert-Child $backup $parent ('.DTEmb-backup-'+$id)
    Move-Item -LiteralPath $install -Destination $backup
    try { Assert-Child $stage $parent ('.DTEmb-stage-'+$id);Assert-Child $install $parent 'DTEmb';Move-Item -LiteralPath $stage -Destination $install }
    catch { Assert-Child $backup $parent ('.DTEmb-backup-'+$id);Assert-Child $install $parent 'DTEmb';Move-Item -LiteralPath $backup -Destination $install;throw }
    $data.phase='installed';Save-State
    if ($data.restart) { Start-Process -FilePath (Join-Path $install 'DTEmb.exe') -WorkingDirectory $install -WindowStyle Normal }
} catch {
    $_ | Out-String | Set-Content -LiteralPath (Join-Path $jobFolder 'error.log') -Encoding UTF8
    exit 1
}
