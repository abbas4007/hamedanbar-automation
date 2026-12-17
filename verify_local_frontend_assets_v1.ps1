$ErrorActionPreference = 'Stop'
$ProjectRoot = (Get-Location).Path
if (-not (Test-Path (Join-Path $ProjectRoot 'manage.py'))) { throw 'Run from the project root.' }

$requiredAssets = @(
    'apps/secretariat/static/secretariat/vendor/bootstrap/css/bootstrap.rtl.min.css',
    'apps/secretariat/static/secretariat/vendor/bootstrap/js/bootstrap.bundle.min.js',
    'apps/secretariat/static/secretariat/vendor/fontawesome/css/all.min.css',
    'apps/secretariat/static/secretariat/vendor/fontawesome/webfonts/fa-solid-900.woff2',
    'apps/secretariat/static/secretariat/vendor/fontawesome/webfonts/fa-regular-400.woff2',
    'apps/secretariat/static/secretariat/vendor/fontawesome/webfonts/fa-brands-400.woff2',
    'apps/secretariat/static/secretariat/vendor/jalalidatepicker/jalalidatepicker.min.css',
    'apps/secretariat/static/secretariat/vendor/jalalidatepicker/jalalidatepicker.min.js',
    'apps/secretariat/static/secretariat/vendor/chartjs/chart.umd.min.js',
    'apps/secretariat/static/secretariat/fonts/Vazirmatn-Variable.woff2',
    'apps/secretariat/static/secretariat/css/local-fonts.css',
    'apps/accounts/static/accounts/images/akss.png'
)
$missing = @($requiredAssets | Where-Object { -not (Test-Path (Join-Path $ProjectRoot $_)) })
if ($missing.Count) {
    Write-Host 'MISSING ASSETS:' -ForegroundColor Red
    $missing | ForEach-Object { Write-Host " - $_" }
    exit 1
}

$sourceFiles = Get-ChildItem (Join-Path $ProjectRoot 'apps') -Recurse -File | Where-Object { $_.Extension -in '.html','.css','.js','.webmanifest' }
$remotePatterns = @(
    'cdn\.jsdelivr\.net',
    'cdnjs\.cloudflare\.com',
    'fonts\.googleapis\.com',
    'fonts\.gstatic\.com',
    'hamedanbar\.ir/static/asset/img/akss\.png'
)
$remoteHits = @()
foreach ($file in $sourceFiles) {
    $hits = Select-String -LiteralPath $file.FullName -Pattern $remotePatterns
    if ($hits) { $remoteHits += $hits }
}

$vendorCss = Get-ChildItem (Join-Path $ProjectRoot 'apps') -Recurse -File -Filter *.css | Where-Object { $_.FullName -match '\\vendor\\' }
$vendorExternalImports = @()
foreach ($file in $vendorCss) {
    $hits = Select-String -LiteralPath $file.FullName -Pattern '@import\s+url\(|@import\s+["'']https?://|url\(["'']?https?://'
    if ($hits) { $vendorExternalImports += $hits }
}

if ($remoteHits.Count -or $vendorExternalImports.Count) {
    Write-Host 'VERIFY: FAIL — external asset references remain.' -ForegroundColor Red
    @($remoteHits + $vendorExternalImports) | ForEach-Object { Write-Host ("{0}:{1}: {2}" -f $_.Path,$_.LineNumber,$_.Line.Trim()) }
    exit 1
}

Write-Host 'LOCAL FRONTEND ASSETS CHECK: PASS' -ForegroundColor Green
Write-Host " - $($requiredAssets.Count) required local assets exist."
Write-Host ' - No targeted CDN, Google Fonts, or legacy background-image asset URLs remain in app HTML, CSS, JS, or webmanifest files.'
Write-Host ' - No direct external CSS imports were found in vendor stylesheets.'
Write-Host 'Note: this is a source/static check. Browser Network verification is still required.' -ForegroundColor Yellow
