#requires -Version 5.1
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$dist = Join-Path $root 'app\dist'
$src = Join-Path $dist 'joefish_app_icon.jpg'
if (-not (Test-Path -LiteralPath $src)) { throw "Icon source missing: $src" }

$source = [System.Drawing.Image]::FromFile($src)
try {
    Write-Output ("icon source: {0}x{1}" -f $source.Width, $source.Height)

    function Save-Resized([string]$OutPath, [int]$Size, [string]$Format) {
        $bmp = New-Object System.Drawing.Bitmap($Size, $Size)
        try {
            $g = [System.Drawing.Graphics]::FromImage($bmp)
            try {
                $g.Clear([System.Drawing.Color]::FromArgb(7, 11, 18))
                $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                $g.DrawImage($source, 0, 0, $Size, $Size)
            } finally {
                $g.Dispose()
            }
            if ($Format -eq 'jpeg') {
                $enc = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
                $ep = New-Object System.Drawing.Imaging.EncoderParameters(1)
                $ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality, [long]88)
                $bmp.Save($OutPath, $enc, $ep)
            } else {
                $tmp = "$OutPath.tmp.png"
                $bmp.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
                Move-Item -LiteralPath $tmp -Destination $OutPath -Force
            }
            $len = (Get-Item -LiteralPath $OutPath).Length
            Write-Output ("{0}: {1}x{1} {2} bytes" -f (Split-Path $OutPath -Leaf), $Size, $len)
        } finally {
            $bmp.Dispose()
        }
    }

    Save-Resized (Join-Path $dist 'pwa-192x192.png') 192 'png'
    Save-Resized (Join-Path $dist 'pwa-512x512.png') 512 'png'
    Save-Resized (Join-Path $dist 'pwa-maskable-512x512.png') 512 'png'
    Save-Resized (Join-Path $dist 'apple-touch-icon.png') 180 'png'
} finally {
    $source.Dispose()
}

# Convert the resized 512 PNG to a real JPEG (source file was locked while loaded).
$png512 = [System.Drawing.Image]::FromFile((Join-Path $dist 'pwa-512x512.png'))
try {
    $enc = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
    $ep = New-Object System.Drawing.Imaging.EncoderParameters(1)
    $ep.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality, [long]88)
    $tmpJpg = (Join-Path $dist 'joefish_app_icon.tmp.jpg')
    $png512.Save($tmpJpg, $enc, $ep)
} finally {
    $png512.Dispose()
}
Move-Item -LiteralPath $tmpJpg -Destination (Join-Path $dist 'joefish_app_icon.jpg') -Force
Write-Output ("joefish_app_icon.jpg: 512x512 {0} bytes" -f (Get-Item (Join-Path $dist 'joefish_app_icon.jpg')).Length)
