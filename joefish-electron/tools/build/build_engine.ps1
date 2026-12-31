#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$Python = $env:JOEFISH_BUILD_PYTHON
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$engineDir = Join-Path $root 'engine-daemon'
$spec = Join-Path $engineDir 'joefish-engine.spec'
$distDir = Join-Path $engineDir 'dist'
$distOnedir = Join-Path $distDir 'joefish-engine'
$resourcesBin = Join-Path $root 'resources-bin'
$targetDir = Join-Path $resourcesBin 'engine'
$legacyOnefile = Join-Path $resourcesBin 'joefish-engine.exe'

if (-not $Python) {
    $venvPython = 'C:\Users\amand\Joe-Fi-h-2.0\.venv\Scripts\python.exe'
    if (Test-Path $venvPython) { $Python = $venvPython } else { $Python = 'python' }
}
if (-not (Test-Path $Python)) {
    $cmd = Get-Command $Python -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Python interpreter not found: $Python" }
    $Python = $cmd.Source
}

& $Python -c "import PyInstaller, sys; print('PyInstaller', PyInstaller.__version__, 'on', sys.version.split()[0])"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller is not installed for $Python" }
$expectedPyInstaller = '6.22.3'
& $Python -c "import PyInstaller,sys; sys.exit(0 if PyInstaller.__version__=='$expectedPyInstaller' else 3)"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller $expectedPyInstaller required (see engine-daemon/requirements.txt); found different version for $Python" }
$env:SOURCE_DATE_EPOCH = '1767225600'

if (Test-Path $distOnedir) { Remove-Item -LiteralPath $distOnedir -Recurse -Force }
if (Test-Path (Join-Path $distDir 'joefish-engine.exe')) { Remove-Item -LiteralPath (Join-Path $distDir 'joefish-engine.exe') -Force }

Push-Location $engineDir
try {
    & $Python -m PyInstaller --noconfirm --clean --distpath $distDir --workpath (Join-Path $engineDir 'build') $spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed with exit code $LASTEXITCODE" }
} finally {
    Pop-Location
}

if (-not (Test-Path (Join-Path $distOnedir 'joefish-engine.exe'))) {
    throw "Expected onedir build output missing: $distOnedir\joefish-engine.exe"
}

if (Test-Path $targetDir) { Remove-Item -LiteralPath $targetDir -Recurse -Force }
New-Item -ItemType Directory -Path $resourcesBin -Force | Out-Null
Copy-Item -LiteralPath $distOnedir -Destination $targetDir -Recurse -Force
if (Test-Path $legacyOnefile) { Remove-Item -LiteralPath $legacyOnefile -Force }

$exe = Join-Path $targetDir 'joefish-engine.exe'
$sha = [System.Security.Cryptography.SHA256]::Create()
try {
  $hash = [BitConverter]::ToString($sha.ComputeHash([System.IO.File]::ReadAllBytes($exe))).Replace('-', '')
} finally {
  $sha.Dispose()
}
$files = Get-ChildItem -LiteralPath $targetDir -Recurse -File
$total = ($files | Measure-Object -Property Length -Sum).Sum
Write-Output ("engine onedir built: {0} files, {1} bytes, exe sha256 {2}" -f $files.Count, $total, $hash)
