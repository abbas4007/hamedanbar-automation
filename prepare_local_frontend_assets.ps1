$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProjectRoot = (Get-Location).Path

function Ensure-ProjectPath([string]$RelativePath) {
    $path = Join-Path $ProjectRoot $RelativePath
    New-Item -ItemType Directory -Force -Path $path | Out-Null
    return $path
}

function Download-Asset([string]$Url, [string]$RelativePath, [int]$MinimumBytes = 100) {
    $destination = Join-Path $ProjectRoot $RelativePath
    $directory = Split-Path -Parent $destination
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
    Write-Host "Downloading $RelativePath" -ForegroundColor Cyan
    Invoke-WebRequest -Uri $Url -OutFile $destination -UseBasicParsing
    $item = Get-Item $destination
    if ($item.Length -lt $MinimumBytes) {
        throw "Downloaded file is unexpectedly small: $RelativePath ($($item.Length) bytes)"
    }
    $hash = (Get-FileHash -Path $destination -Algorithm SHA256).Hash
    Write-Host ("  OK  {0:N0} bytes  SHA256 {1}" -f $item.Length, $hash) -ForegroundColor Green
}

# 1) Bootstrap 5.3.3 (keep the version already referenced by the templates).
$bootstrapCss = 'apps/secretariat/static/secretariat/vendor/bootstrap/css/bootstrap.rtl.min.css'
$bootstrapJs  = 'apps/secretariat/static/secretariat/vendor/bootstrap/js/bootstrap.bundle.min.js'
Download-Asset 'https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.rtl.min.css' $bootstrapCss 50000
Download-Asset 'https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js' $bootstrapJs 50000

# 2) Font Awesome Free 6.5.2; CSS relative paths expect ../webfonts.
$faCss = 'apps/secretariat/static/secretariat/vendor/fontawesome/css/all.min.css'
Download-Asset 'https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/css/all.min.css' $faCss 10000
$fontAwesomeFonts = @(
    'fa-brands-400.woff2',
    'fa-regular-400.woff2',
    'fa-solid-900.woff2',
    'fa-v4compatibility.woff2'
)
foreach ($font in $fontAwesomeFonts) {
    $url = "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/webfonts/$font"
    $relative = "apps/secretariat/static/secretariat/vendor/fontawesome/webfonts/$font"
    Download-Asset $url $relative 1000
}

# 3) JalaliDatePicker 1.0.0; dependency-free package.
$jalaliCss = 'apps/secretariat/static/secretariat/vendor/jalalidatepicker/jalalidatepicker.min.css'
$jalaliJs  = 'apps/secretariat/static/secretariat/vendor/jalalidatepicker/jalalidatepicker.min.js'
Download-Asset 'https://cdn.jsdelivr.net/npm/@majidh1/jalalidatepicker@1.0.0/dist/jalalidatepicker.min.css' $jalaliCss 1000
Download-Asset 'https://cdn.jsdelivr.net/npm/@majidh1/jalalidatepicker@1.0.0/dist/jalalidatepicker.min.js' $jalaliJs 1000

# 4) Chart.js 4.4.7 UMD build (used by the management dashboard).
$chartJs = 'apps/secretariat/static/secretariat/vendor/chartjs/chart.umd.min.js'
Download-Asset 'https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js' $chartJs 50000

# 5) Reuse the repository's existing Vazirmatn font after validating its WOFF2 signature.
$fontSource = Join-Path $ProjectRoot 'apps/members/static/members/fonts/Vazirmatn-Variable.woff2'
$fontTarget = Join-Path $ProjectRoot 'apps/secretariat/static/secretariat/fonts/Vazirmatn-Variable.woff2'
if (-not (Test-Path $fontSource)) {
    throw "Existing Vazirmatn source font was not found: $fontSource"
}
$fontBytes = [System.IO.File]::ReadAllBytes($fontSource)
if ($fontBytes.Length -lt 50000 -or [System.Text.Encoding]::ASCII.GetString($fontBytes, 0, 4) -ne 'wOF2') {
    throw "Existing Vazirmatn file does not look like a valid WOFF2 font. No font was copied."
}
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $fontTarget) | Out-Null
Copy-Item -LiteralPath $fontSource -Destination $fontTarget -Force
$fontItem = Get-Item $fontTarget
$fontHash = (Get-FileHash -Path $fontTarget -Algorithm SHA256).Hash
Write-Host ("  OK  local Vazirmatn copied: {0:N0} bytes  SHA256 {1}" -f $fontItem.Length, $fontHash) -ForegroundColor Green

# 6) Copy the old background image into this project's own static directory.
$imageRelative = 'apps/accounts/static/accounts/images/akss.png'
Download-Asset 'https://hamedanbar.ir/static/asset/img/akss.png' $imageRelative 1000

Write-Host ''
Write-Host 'Local frontend assets are ready. Templates have NOT been modified.' -ForegroundColor Green
Write-Host 'Next: replace the remote asset references in Django templates with {% static %} paths, then run collectstatic and browser Network checks.' -ForegroundColor Yellow
