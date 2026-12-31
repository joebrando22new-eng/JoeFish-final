#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$ExePath = '',
    [string]$Version = ''
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $ExePath) { $ExePath = Join-Path $root 'out\win-unpacked\JoeFish.exe' }
$rcedit = Join-Path $root 'tools\bin\rcedit-x64.exe'
$icon = Join-Path $root 'tools\bin\joefish-original-1.ico'

foreach ($p in @($ExePath, $rcedit, $icon)) {
    if (-not (Test-Path -LiteralPath $p)) { throw "Required stamping input missing: $p" }
}
if (-not $Version) { $Version = (Get-Content (Join-Path $root 'VERSION')).Trim() }

function Get-Sha256Hex([string]$Path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha.ComputeHash([System.IO.File]::ReadAllBytes($Path))).Replace('-', '')
    } finally {
        $sha.Dispose()
    }
}
$toolHashesPath = Join-Path $root 'tools\bin\tool-hashes.json'
if (Test-Path -LiteralPath $toolHashesPath) {
    $toolHashes = Get-Content -LiteralPath $toolHashesPath -Raw | ConvertFrom-Json
    $pairs = @(@($rcedit, $toolHashes.'rcedit-x64.exe'), @($icon, $toolHashes.'joefish-original-1.ico'))
    foreach ($pair in $pairs) {
        if ($pair[1] -and (Get-Sha256Hex $pair[0]) -ne $pair[1]) { throw "Tool hash mismatch: $($pair[0])" }
    }
}

$productVersion = if ($Version -match '^\d+\.\d+\.\d+$') { "$Version.0" } else { $Version }
$stampArgs = @(
    $ExePath,
    '--set-icon', $icon,
    '--set-file-version', $Version,
    '--set-product-version', $productVersion,
    '--set-version-string', 'CompanyName', 'JoeFish Systems',
    '--set-version-string', 'FileDescription', 'JoeFish 2.0',
    '--set-version-string', 'ProductName', 'JoeFish 2.0',
    '--set-version-string', 'OriginalFilename', 'JoeFish.exe',
    '--set-version-string', 'InternalName', 'JoeFish',
    '--set-version-string', 'LegalCopyright', 'Copyright (c) 2026 JoeFish Systems'
)

& $rcedit @stampArgs
if ($LASTEXITCODE -ne 0) { throw "rcedit failed with exit code $LASTEXITCODE" }

$info = (Get-Item -LiteralPath $ExePath).VersionInfo
if ($info.FileVersion -notlike "$Version*") { throw "FileVersion stamp mismatch: $($info.FileVersion)" }
if ($info.ProductVersion -notlike "$productVersion*" -and $info.ProductVersion -notlike "$Version*") {
    throw "ProductVersion stamp mismatch: $($info.ProductVersion)"
}
Write-Output ("stamped {0}: FileVersion={1} ProductVersion={2} Company={3}" -f $ExePath, $info.FileVersion, $info.ProductVersion, $info.CompanyName)
