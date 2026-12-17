param(
    [switch]$Apply
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = (Get-Location).Path
if (-not (Test-Path (Join-Path $ProjectRoot 'manage.py'))) {
    throw 'Run this script from the project root (the folder containing manage.py).'
}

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
    'apps/accounts/static/accounts/images/akss.png'
)
foreach ($asset in $requiredAssets) {
    if (-not (Test-Path (Join-Path $ProjectRoot $asset))) {
        throw "Required local asset is missing: $asset"
    }
}

$targets = @(
    'apps/accounts/templates/accounts/auth_base.html',
    'apps/accounts/templates/accounts/staff_management_base.html',
    'apps/accounts/templates/accounts/staff_password_reset_done.html',
    'apps/accounts/templates/accounts/staff_password_reset_new_password.html',
    'apps/accounts/templates/accounts/staff_password_reset_request.html',
    'apps/accounts/templates/accounts/staff_password_reset_verify.html',
    'apps/auditlog/templates/auditlog/event_detail.html',
    'apps/auditlog/templates/auditlog/event_list.html',
    'apps/members/templates/members/lawyer_portal_base.html',
    'apps/secretariat/templates/secretariat/base.html',
    'apps/secretariat/templates/secretariat/management_dashboard.html'
)

$replacements = [ordered]@{
    'https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.rtl.min.css' = "{% static 'secretariat/vendor/bootstrap/css/bootstrap.rtl.min.css' %}"
    'https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js' = "{% static 'secretariat/vendor/bootstrap/js/bootstrap.bundle.min.js' %}"
    'https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/css/all.min.css' = "{% static 'secretariat/vendor/fontawesome/css/all.min.css' %}"
    'https://cdn.jsdelivr.net/npm/@majidh1/jalalidatepicker@1.0.0/dist/jalalidatepicker.min.css' = "{% static 'secretariat/vendor/jalalidatepicker/jalalidatepicker.min.css' %}"
    'https://cdn.jsdelivr.net/npm/@majidh1/jalalidatepicker@1.0.0/dist/jalalidatepicker.min.js' = "{% static 'secretariat/vendor/jalalidatepicker/jalalidatepicker.min.js' %}"
    'https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js' = "{% static 'secretariat/vendor/chartjs/chart.umd.min.js' %}"
    'https://hamedanbar.ir/static/asset/img/akss.png' = "{% static 'accounts/images/akss.png' %}"
}

$fontCssRelative = 'apps/secretariat/static/secretariat/css/local-fonts.css'
$fontCssContent = @'
/* Locally hosted project fonts. No external font service is required. */
@font-face {
  font-family: "Vazirmatn";
  src: url("../fonts/Vazirmatn-Variable.woff2") format("woff2");
  font-style: normal;
  font-weight: 100 900;
  font-display: swap;
}
'@
$fontLink = '<link rel="stylesheet" href="{% static ''secretariat/css/local-fonts.css'' %}">'

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$changes = New-Object System.Collections.Generic.List[object]
$planned = @{}
$fontCssPath = Join-Path $ProjectRoot $fontCssRelative
if (-not (Test-Path $fontCssPath)) {
    $planned[$fontCssRelative] = $fontCssContent
    $changes.Add([pscustomobject]@{ File = $fontCssRelative; Changes = 'Create local Vazirmatn @font-face stylesheet' })
}

foreach ($relative in $targets) {
    $path = Join-Path $ProjectRoot $relative
    if (-not (Test-Path $path)) {
        Write-Warning "Template not found; skipped: $relative"
        continue
    }
    $content = [System.IO.File]::ReadAllText($path)
    $before = $content
    $fileChanges = New-Object System.Collections.Generic.List[string]

    foreach ($entry in $replacements.GetEnumerator()) {
        if ($content.Contains([string]$entry.Key)) {
            $content = $content.Replace([string]$entry.Key, [string]$entry.Value)
            $fileChanges.Add("Replace asset URL: $($entry.Key)")
        }
    }

    # Remove Google Fonts stylesheet and preconnect tags; all font faces are now local.
    $googleLinkPattern = '(?is)<link\b(?=[^>]*https://fonts\.(?:googleapis|gstatic)\.com)[^>]*>'
    if ([regex]::IsMatch($content, $googleLinkPattern)) {
        # Remove a stray period found immediately before one Google Fonts tag in a reset template.
        $content = [regex]::Replace($content, '(?is)\.(?=\s*<link\b(?=[^>]*https://fonts\.(?:googleapis|gstatic)\.com))', '')
        $content = [regex]::Replace($content, $googleLinkPattern, '')
        $fileChanges.Add('Remove Google Fonts and preconnect references')
    }

    if ($before -match 'https://fonts\.(?:googleapis|gstatic)\.com') {
        if ($content -notmatch [regex]::Escape("secretariat/css/local-fonts.css")) {
            if ($content -notmatch '\{%\s*load\s+static\s*%\}') {
                $extendsMatch = [regex]::Match($content, '(?m)^\s*{%\s*extends\s+[^%]+%}[^\r\n]*(?:\r?\n|$)')
                if ($extendsMatch.Success) {
                    $insertAt = $extendsMatch.Index + $extendsMatch.Length
                    $content = $content.Insert($insertAt, "{% load static %}`r`n")
                } else {
                    $content = "{% load static %}`r`n" + $content
                }
                $fileChanges.Add('Add Django static template tag')
            }
            if ($content -match '(?i)</head>') {
                $content = [regex]::Replace($content, '(?i)</head>', "    $fontLink`r`n</head>", 1)
                $fileChanges.Add('Load local Vazirmatn stylesheet')
            } else {
                throw "Could not find </head> to insert local font stylesheet: $relative"
            }
        }
    }

    if ($content -match '\{%\s*static\s+' -and $content -notmatch '\{%\s*load\s+static\s*%\}') {
        $extendsMatch = [regex]::Match($content, '(?m)^\s*{%\s*extends\s+[^%]+%}[^\r\n]*(?:\r?\n|$)')
        if ($extendsMatch.Success) {
            $insertAt = $extendsMatch.Index + $extendsMatch.Length
            $content = $content.Insert($insertAt, "{% load static %}`r`n")
        } else {
            $content = "{% load static %}`r`n" + $content
        }
        $fileChanges.Add('Add Django static template tag')
    }

    if ($content -ne $before) {
        $planned[$relative] = $content
        $changes.Add([pscustomobject]@{ File = $relative; Changes = ($fileChanges -join '; ') })
    }
}

if ($changes.Count -eq 0) {
    Write-Host 'No template changes were necessary. All targeted references may already be local.' -ForegroundColor Green
    exit 0
}

Write-Host ''
if (-not $Apply) {
    Write-Host 'DRY RUN — planned changes:' -ForegroundColor Yellow
    $changes | Format-Table -AutoSize
    Write-Host 'No files were modified. Re-run with -Apply to create backups and apply these changes.' -ForegroundColor Yellow
    exit 0
}

$backupRoot = Join-Path $env:TEMP ("hmdbareblagh-local-assets-v1-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Force -Path $backupRoot | Out-Null
foreach ($change in $changes) {
    $relative = $change.File
    $destination = Join-Path $ProjectRoot $relative
    if (Test-Path $destination) {
        $backupPath = Join-Path $backupRoot $relative
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $backupPath) | Out-Null
        Copy-Item -LiteralPath $destination -Destination $backupPath -Force
    }
    $newContent = $planned[$relative]
    $targetPath = Join-Path $ProjectRoot $relative
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $targetPath) | Out-Null
    [System.IO.File]::WriteAllText($targetPath, [string]$newContent, $utf8NoBom)
}

Write-Host 'LOCAL FRONTEND TEMPLATE PATCH: APPLIED' -ForegroundColor Green
$changes | Format-Table -AutoSize
Write-Host "Backups: $backupRoot" -ForegroundColor Cyan
