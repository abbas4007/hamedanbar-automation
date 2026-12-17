# بهینه‌سازی Inbox با UNION ALL

این بسته فقط QuerySet شاخه «نیازمند اقدام» در `apps/secretariat/views.py` را به دو شاخه مستقل تبدیل می‌کند:

1. نامه‌های خطاب به واحدهای مجاز کاربر
2. ارجاع‌های شخصی خطاب به همان کاربر در محدوده واحدهای مجاز

دو شاخه با `UNION ALL` ترکیب می‌شوند. قید دیتابیس `sec_delivery_one_rcpt` تضمین می‌کند هر Delivery دقیقاً یک گیرنده (واحد یا کاربر) دارد؛ بنابراین دو شاخه روی هم نمی‌افتند.

فیلترهای وضعیت، جست‌وجو، تاریخ و سیاست محرمانگی قبل از UNION روی هر شاخه اعمال می‌شوند. جست‌وجوی چندمقداری ارجاع‌های فرزند در هر شاخه `distinct()` می‌گیرد. Pagination و مرتب‌سازی نهایی پس از ترکیب انجام می‌شوند.

باکس‌های «ارجاع‌های من» و «همه سوابق»، داشبورد و مسیرهای جزئیات دست‌نخورده می‌مانند. هیچ Migration، مدل، داده یا ایندکس دائمی تغییر نمی‌کند.

## نصب در PowerShell

فایل ZIP را در Downloads قرار دهید و از ریشه پروژه، در حالی که venv فعال است، اجرا کنید:

```powershell
$ErrorActionPreference="Stop"; $z="$env:USERPROFILE\Downloads\hmb_delivery_union_all_v1.zip"; if(!(Test-Path $z)){throw "ZIP در Downloads پیدا نشد"}; Expand-Archive $z -DestinationPath . -Force; python .\hmb_delivery_union_all_v1\install_delivery_union_all.py; if($LASTEXITCODE -ne 0){throw "نصب ناموفق بود"}; python manage.py check; if($LASTEXITCODE -ne 0){throw "Django check ناموفق بود"}; python manage.py test apps.secretariat
```

نصاب فقط در صورت تطبیق دقیق نسخه V3 بررسی‌شده نصب می‌کند؛ در صورت تفاوت فایل، هیچ تغییری اعمال نمی‌کند. قبل از نوشتن، نسخه قبلی `views.py` در `.delivery-union-all-backups` نگهداری می‌شود.
