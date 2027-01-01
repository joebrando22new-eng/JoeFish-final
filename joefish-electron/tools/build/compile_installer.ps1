#requires -Version 5.1
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$nsisDir = Join-Path $root 'tools\bin\nsis'
$makensis = Join-Path $nsisDir 'makensis.exe'
$appVersion = (Get-Content (Join-Path $root 'VERSION')).Trim()
$script = Join-Path $root ("installer\joefish-{0}.nsi" -f $appVersion)
$outFile = Join-Path $root ("release\JoeFish-{0}-Setup-x64.exe" -f $appVersion)

function Get-Sha256Hex([string]$Path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha.ComputeHash([System.IO.File]::ReadAllBytes($Path))).Replace('-', '')
    } finally {
        $sha.Dispose()
    }
}

foreach ($p in @($makensis, $script)) {
    if (-not (Test-Path -LiteralPath $p)) { throw "Required NSIS input missing: $p" }
}

$outUnpacked = Join-Path $root 'out\win-unpacked'
$required = @(
    'JoeFish.exe',
    'resources\app.asar',
    'resources\bin\joefish-win32-bridge.exe',
    'resources\bin\engine\joefish-engine.exe',
    'resources\bin\run.exe'
)
$missing = @()
foreach ($rel in $required) {
    $fp = Join-Path $outUnpacked $rel
    if (-not (Test-Path -LiteralPath $fp) -or (Get-Item -LiteralPath $fp).Length -eq 0) { $missing += $rel }
}
if ($missing.Count -gt 0) {
    throw ("Installer payload incomplete: " + ($missing -join ', ') + "; run the Electron build first")
}
$bridgeHash = Get-Sha256Hex (Join-Path $outUnpacked 'resources\bin\joefish-win32-bridge.exe')
# The pinned bridge hash lives in tool-hashes.json (single source of truth);
# the literal below is only a fallback for trees without the hash file.
$expectedBridgeHash = '2D0F32C7E40108D89833D0463A9A2DFCE900FF7EEB54E4BE6638C86642CB2B00'
$toolHashesPath = Join-Path $root 'tools\bin\tool-hashes.json'
if (Test-Path -LiteralPath $toolHashesPath) {
    $toolHashes = Get-Content -LiteralPath $toolHashesPath -Raw | ConvertFrom-Json
    if ($toolHashes.'resources-bin/joefish-win32-bridge.exe') {
        $expectedBridgeHash = $toolHashes.'resources-bin/joefish-win32-bridge.exe'
    }
}
if ($bridgeHash -ne $expectedBridgeHash) { throw "Bridge hash mismatch: $bridgeHash" }
Write-Output "installer preflight OK: payload complete, bridge sha256 $bridgeHash"
if (Test-Path -LiteralPath $toolHashesPath) {
    $toolHashes = Get-Content -LiteralPath $toolHashesPath -Raw | ConvertFrom-Json
    $expectedMakensis = $toolHashes.'nsis/makensis.exe'
    if ($expectedMakensis -and (Get-Sha256Hex $makensis) -ne $expectedMakensis) { throw "makensis.exe hash mismatch" }
    $expectedRun = $toolHashes.'resources-bin/run.exe'
    if ($expectedRun -and (Get-Sha256Hex (Join-Path $outUnpacked 'resources\bin\run.exe')) -ne $expectedRun) { throw "run.exe hash mismatch" }
}
New-Item -ItemType Directory -Path (Join-Path $root 'release') -Force | Out-Null
if (Test-Path -LiteralPath $outFile) { Remove-Item -LiteralPath $outFile -Force }

$oldNsisDir = $env:NSISDIR
$env:NSISDIR = $nsisDir
Push-Location $root
try {
    & $makensis '/V2' "/DAPP_VERSION=$appVersion" $script
    if ($LASTEXITCODE -ne 0) { throw "makensis failed with exit code $LASTEXITCODE" }
} finally {
    Pop-Location
    if ($null -eq $oldNsisDir) { Remove-Item Env:NSISDIR -ErrorAction SilentlyContinue } else { $env:NSISDIR = $oldNsisDir }
}
if (-not (Test-Path -LiteralPath $outFile)) { throw "Installer was not produced: $outFile" }
$hash = Get-Sha256Hex -Path $outFile
$len = (Get-Item -LiteralPath $outFile).Length
Write-Output ("installer compiled: {0} bytes, sha256 {1}" -f $len, $hash)


