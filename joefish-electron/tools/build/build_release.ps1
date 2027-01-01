#requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$SkipEngine,
    [switch]$SkipInstaller,
    [switch]$SkipConfigChecks
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$python = $env:JOEFISH_BUILD_PYTHON
if (-not $python) {
    $venvPython = 'C:\Users\amand\Joe-Fi-h-2.0\.venv\Scripts\python.exe'
    if (Test-Path $venvPython) { $python = $venvPython } else { $python = 'python' }
}

function Invoke-PowerShellScript([string]$ScriptPath, [string[]]$Arguments = @()) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ScriptPath @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Script failed ($LASTEXITCODE): $ScriptPath" }
}

function Get-Sha256Hex([string]$Path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha.ComputeHash([System.IO.File]::ReadAllBytes($Path))).Replace('-', '')
    } finally {
        $sha.Dispose()
    }
}

if (-not $SkipConfigChecks) {
    & $python (Join-Path $root 'tools\build\sync_rules_spec.py') --check
    if ($LASTEXITCODE -ne 0) { throw 'rules-spec drift check failed' }
    & $python (Join-Path $root 'tools\patch\patch_renderer.py') --check
    if ($LASTEXITCODE -ne 0) { throw 'renderer patch drift check failed' }
}

if (-not $SkipEngine) {
    Invoke-PowerShellScript (Join-Path $PSScriptRoot 'build_engine.ps1')
}

$outUnpacked = Join-Path $root 'out\win-unpacked'
if (Test-Path -LiteralPath $outUnpacked) { Remove-Item -LiteralPath $outUnpacked -Recurse -Force }

$env:SOURCE_DATE_EPOCH = '1767225600'
$builder = Join-Path $root 'node_modules\.bin\electron-builder.cmd'
if (-not (Test-Path -LiteralPath $builder)) { throw "electron-builder not installed: $builder" }
Push-Location $root
try {
    & $builder --win --dir --x64
    if ($LASTEXITCODE -ne 0) { throw "electron-builder failed with exit code $LASTEXITCODE" }
} finally {
    Pop-Location
}

foreach ($junk in @('version', 'resources\default_app.asar', 'resources\bin\joefish-engine.exe')) {
    $jp = Join-Path $outUnpacked $junk
    if (Test-Path -LiteralPath $jp) { Remove-Item -LiteralPath $jp -Recurse -Force }
}

$required = @(
    'JoeFish.exe',
    'resources\app.asar',
    'resources\bin\joefish-win32-bridge.exe',
    'resources\bin\engine\joefish-engine.exe',
    'resources\bin\run.exe'
)
foreach ($rel in $required) {
    if (-not (Test-Path -LiteralPath (Join-Path $outUnpacked $rel))) {
        throw "Required packaged file missing: $rel"
    }
}
foreach ($forbidden in @('version', 'resources\default_app.asar', 'resources\bin\joefish-engine.exe')) {
    if (Test-Path -LiteralPath (Join-Path $outUnpacked $forbidden)) {
        throw "Forbidden stale file remained in payload: $forbidden"
    }
}

& node (Join-Path $PSScriptRoot 'check_asar.cjs') (Join-Path $outUnpacked 'resources\app.asar') (Join-Path $root 'tools\verify\expected-asar-files.txt')
if ($LASTEXITCODE -ne 0) { throw "check_asar failed with exit code $LASTEXITCODE" }

Invoke-PowerShellScript (Join-Path $PSScriptRoot 'stamp_exe.ps1')

$packagedExe = Join-Path $outUnpacked 'JoeFish.exe'
& node (Join-Path $PSScriptRoot 'flip_fuses.cjs') $packagedExe
if ($LASTEXITCODE -ne 0) { throw "flip_fuses failed with exit code $LASTEXITCODE" }
Invoke-PowerShellScript (Join-Path $PSScriptRoot 'sign.ps1') @('-FilePath', $packagedExe)

$ver = (Get-Content (Join-Path $root 'VERSION')).Trim()
$installerName = "JoeFish-$ver-Setup-x64.exe"
if (-not $SkipInstaller) {
    Invoke-PowerShellScript (Join-Path $PSScriptRoot 'compile_installer.ps1')
    $installerPath = Join-Path $root "release\$installerName"
    if (Test-Path -LiteralPath $installerPath) {
        Invoke-PowerShellScript (Join-Path $PSScriptRoot 'sign.ps1') @('-FilePath', $installerPath)
    }
}

$asarPath = Join-Path $outUnpacked 'resources\app.asar'
$exePath = Join-Path $outUnpacked 'JoeFish.exe'
$engineExe = Join-Path $outUnpacked 'resources\bin\engine\joefish-engine.exe'
$bridgeExe = Join-Path $outUnpacked 'resources\bin\joefish-win32-bridge.exe'
$installer = Join-Path $root "release\$installerName"
$manifest = [ordered]@{
    builtAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    version = $ver
    exe = @{ path = 'out\win-unpacked\JoeFish.exe'; bytes = (Get-Item $exePath).Length; sha256 = (Get-Sha256Hex $exePath) }
    asar = @{ path = 'out\win-unpacked\resources\app.asar'; bytes = (Get-Item $asarPath).Length; sha256 = (Get-Sha256Hex $asarPath) }
    engine = @{ path = 'out\win-unpacked\resources\bin\engine\joefish-engine.exe'; bytes = (Get-Item $engineExe).Length; sha256 = (Get-Sha256Hex $engineExe); files = (Get-ChildItem (Join-Path $outUnpacked 'resources\bin\engine') -Recurse -File).Count }
    bridge = @{ bytes = (Get-Item $bridgeExe).Length; sha256 = (Get-Sha256Hex $bridgeExe) }
}
if (Test-Path -LiteralPath $installer) {
    $manifest.installer = @{ path = "release\$installerName"; bytes = (Get-Item $installer).Length; sha256 = (Get-Sha256Hex $installer) }
}
$manifestPath = Join-Path $root 'release\build-manifest.json'
$manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
$sumLines = @(
    "$(Get-Sha256Hex $exePath)  JoeFish.exe",
    "$(Get-Sha256Hex $asarPath)  app.asar",
    "$(Get-Sha256Hex $engineExe)  joefish-engine.exe"
)
if (Test-Path -LiteralPath $installer) { $sumLines += "$(Get-Sha256Hex $installer)  $installerName" }
$sumLines | Set-Content -LiteralPath (Join-Path $root 'release\SHA256SUMS.txt') -Encoding UTF8
& node (Join-Path $PSScriptRoot 'generate_sbom.cjs') (Join-Path $root 'release\sbom.cyclonedx.json') $root
if ($LASTEXITCODE -ne 0) { throw "generate_sbom failed with exit code $LASTEXITCODE" }
& node (Join-Path $PSScriptRoot 'generate_update_metadata.cjs') $manifestPath (Join-Path $root 'release\update.json')
if ($LASTEXITCODE -ne 0) { throw "generate_update_metadata failed with exit code $LASTEXITCODE" }
Write-Output ("build manifest: {0}" -f $manifestPath)
$manifest | ConvertTo-Json -Depth 5


