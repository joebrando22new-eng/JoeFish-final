#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$FilePath
)

$ErrorActionPreference = 'Stop'

# Optional Authenticode signing hook. Without a certificate this is a no-op
# (with a warning) so unsigned builds remain reproducible; set
# JOEFISH_SIGN_PFX (+ JOEFISH_SIGN_PASSWORD / JOEFISH_SIGN_TIMESTAMP /
# JOEFISH_SIGNTOOL) to sign JoeFish.exe and the installer in build_release.ps1.
if (-not $env:JOEFISH_SIGN_PFX) {
    Write-Warning "Authenticode signing skipped (JOEFISH_SIGN_PFX not set): $FilePath"
    return
}
if (-not (Test-Path -LiteralPath $FilePath)) { throw "File to sign not found: $FilePath" }
if (-not (Test-Path -LiteralPath $env:JOEFISH_SIGN_PFX)) { throw "Signing PFX not found: $env:JOEFISH_SIGN_PFX" }

$signtool = $env:JOEFISH_SIGNTOOL
if (-not $signtool) {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { $signtool = $cmd.Source }
}
if (-not $signtool -or -not (Test-Path -LiteralPath $signtool)) {
    throw "signtool.exe not found; set JOEFISH_SIGNTOOL to its full path"
}

$signArgs = @('sign', '/fd', 'SHA256', '/f', $env:JOEFISH_SIGN_PFX)
if ($env:JOEFISH_SIGN_PASSWORD) { $signArgs += @('/p', $env:JOEFISH_SIGN_PASSWORD) }
if ($env:JOEFISH_SIGN_TIMESTAMP) { $signArgs += @('/tr', $env:JOEFISH_SIGN_TIMESTAMP, '/td', 'SHA256') }
$signArgs += $FilePath

& $signtool @signArgs
if ($LASTEXITCODE -ne 0) { throw "signtool failed with exit code $LASTEXITCODE for $FilePath" }
Write-Output "signed: $FilePath"
