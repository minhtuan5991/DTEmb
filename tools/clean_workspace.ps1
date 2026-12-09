param([switch]$SourcesOnly,[switch]$KeepDevelopmentEnvironment,[switch]$WhatIf)
$ErrorActionPreference='Stop'
$root=[IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot)).TrimEnd('\')
if (-not (Test-Path -LiteralPath (Join-Path $root 'muitheu\__init__.py'))) { throw 'Not a DTEmb workspace.' }
$versionText=Get-Content -LiteralPath (Join-Path $root 'muitheu\__init__.py') -Raw
if ($versionText -notmatch '__version__\s*=\s*["'']([0-9]+\.[0-9]+\.[0-9]+)["'']') { throw 'Version missing.' }
$version=$Matches[1]
$script:removedBytes=[long]0;$script:removedItems=0
function Remove-WorkspaceItem([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return }
    $target=(Get-Item -LiteralPath $path -Force).FullName
    if (-not $target.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase)) { throw ('Outside workspace: '+$target) }
    $item=Get-Item -LiteralPath $target -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw ('Refusing linked path: '+$target) }
    if ($item.PSIsContainer) {
        $files=Get-ChildItem -LiteralPath $target -Recurse -File -Force
        $script:removedBytes+=($files | Measure-Object -Property Length -Sum).Sum
        $script:removedItems+=$files.Count
    } else { $script:removedBytes+=$item.Length;$script:removedItems++ }
    if ($WhatIf) { Write-Output ('Would remove: '+$target);return }
    Remove-Item -LiteralPath $target -Force -Recurse
}
# These are generated research/acceptance artifacts, not user project locations.
$documents=@('UPDATES.md','ARCHITECTURE.md','CHANGELOG.md')
foreach ($item in Get-ChildItem -LiteralPath (Join-Path $root 'docs') -Force) {
    if ($item.Name -notin $documents) { Remove-WorkspaceItem $item.FullName }
}
$tools=@('bootstrap_vendor.py','build.ps1','clean_workspace.ps1','github_release.py','make_icon.py',
 'prepare_release.py','package_release.py','verify_frozen_source.py','verify_packaged.py','verify_portable.py',
 'verify_inkstitch.py','verify_objects.py','verify_productivity.py','verify_workspace.py')
foreach ($item in Get-ChildItem -LiteralPath (Join-Path $root 'tools') -File -Force) {
    if ($item.Name -notin $tools) { Remove-WorkspaceItem $item.FullName }
}
$fixtures=@('Huy_hieu_Saigon.png','Chu_O_trong_va_trang.png','Chuyen_sac_nhieu_hat.png',
 'legacy/Huy_hieu_Saigon_0.1.2.muitheu','legacy/Huy_hieu_Saigon_0.1.2.commands.sha256',
 'advanced/Huy_hieu_Saigon_nang_cao.muitheu','advanced/Chu_O_trong_va_trang_nang_cao.muitheu',
 'inkstitch/Mang_vector.muitheu','objects/Chinh_vung_va_Satin.muitheu',
 'productivity/Chu_theu_va_phoi_mau.muitheu','productivity/Chu_tieng_Viet.muitheu',
 'productivity/Phoi_hai_mau_thu_nghiem.muitheu','productivity/Danh_sach_ten.csv','import/Mang_vector.svg','import/Mang_vector.pdf')
$examples=Join-Path $root 'examples'
foreach ($item in Get-ChildItem -LiteralPath $examples -Recurse -File -Force) {
    $relative=$item.FullName.Substring($examples.Length+1).Replace('\','/')
    if ($relative -notin $fixtures) { Remove-WorkspaceItem $item.FullName }
}
foreach ($dir in Get-ChildItem -LiteralPath $examples -Recurse -Directory | Sort-Object { $_.FullName.Length } -Descending) {
    if (-not (Get-ChildItem -LiteralPath $dir.FullName -Force | Select-Object -First 1)) { Remove-WorkspaceItem $dir.FullName }
}
Remove-WorkspaceItem (Join-Path $root 'Mo-MuiTheu.cmd')
if (-not $SourcesOnly) {
    $app=Join-Path $root 'dist\DTEmb'
    $manifest=Join-Path $app 'installed-files.json'
    $receipt=Join-Path $root ('release\PORTABLE-CHECK-'+$version+'.json')
    if (-not (Test-Path -LiteralPath $manifest) -or -not (Test-Path -LiteralPath $receipt)) { throw 'Verify the current portable app before deleting old versions.' }
    $installed=Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
    $checked=Get-Content -LiteralPath $receipt -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($installed.version -ne $version -or $checked.version -ne $version -or -not $checked.zip_crc_ok) { throw 'Portable verification does not match current version.' }
    foreach ($process in Get-Process -Name DTEmb,MuiTheu -ErrorAction SilentlyContinue) {
        if ($process.Path -and $process.Path.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Close DTEmb before cleanup.' }
    }
    foreach ($item in Get-ChildItem -LiteralPath (Join-Path $root 'dist') -Force) {
        if ($item.Name -ne 'DTEmb') { Remove-WorkspaceItem $item.FullName }
    }
    $releaseFiles=@("DTEmb-$version-Windows-x64.zip","SHA256SUMS-$version.json","PORTABLE-CHECK-$version.json",'update.json')
    foreach ($item in Get-ChildItem -LiteralPath (Join-Path $root 'release') -Force) {
        if ($item.Name -notin $releaseFiles) { Remove-WorkspaceItem $item.FullName }
    }
    foreach ($name in @('.runtime','build','.pytest_cache')) { Remove-WorkspaceItem (Join-Path $root $name) }
    if (-not $KeepDevelopmentEnvironment) {
        foreach ($name in @('.venv','muitheu\vendor\inkstitch\runtime','muitheu\vendor\zigzag\zigzag-cli.exe')) { Remove-WorkspaceItem (Join-Path $root $name) }
    }
    # Only development source caches; the packaged runtime is never traversed here.
    foreach ($name in @('muitheu','tools','tests')) {
        foreach ($dir in Get-ChildItem -LiteralPath (Join-Path $root $name) -Directory -Recurse -Force | Where-Object Name -eq '__pycache__' | Sort-Object { $_.FullName.Length } -Descending) {
            Remove-WorkspaceItem $dir.FullName
        }
    }
}
[pscustomobject]@{version=$version;what_if=[bool]$WhatIf;removed_files=$script:removedItems;removed_bytes=$script:removedBytes;removed_gib=[Math]::Round($script:removedBytes/1GB,2)} | ConvertTo-Json
