# صندوق پیامک داخلی توسعه (بدون قاصدک)

این قابلیت برای زمانی است که توسعه‌دهنده در خانه یا شبکه‌ای غیر از IP مجاز قاصدک کار می‌کند. در حالت `internal` هیچ درخواست HTTP به قاصدک یا اپراتور ارسال نمی‌شود؛ متن پیامک در دیتابیس محلی ثبت و در Django Admin برای Superuser قابل مشاهده می‌شود.

## نصب

ZIP را کنار `manage.py` استخراج و اجرا کنید:

```powershell
python .\internal_sms_package\install_internal_sms.py
```

سپس Migration مدل جدید را بسازید و اعمال کنید:

```powershell
python manage.py makemigrations accounts
python manage.py migrate
python manage.py check
python manage.py test apps.accounts.test_internal_sms_backends
```

## فعال‌سازی در خانه

در یک PowerShell اجرا کنید:

```powershell
[Environment]::SetEnvironmentVariable("SMS_DELIVERY_MODE", "internal", "User")
$env:SMS_DELIVERY_MODE = "internal"
```

تمام پنجره‌های Django و Celery Worker را ببندید و از PowerShellهای تازه باز کنید تا متغیر جدید به همه پردازش‌ها برسد. سپس Django، Worker و Beat را بالا بیاورید.

صندوق پیامک داخلی در مسیر زیر است:

`/admin/accounts/developmentsmsmessage/`

فقط Superuser و فقط هنگامی که `DEBUG=True` است به آن دسترسی دارد. پیامک‌های OTP و بازیابی رمز پس از زمان انقضا در صفحه جزئیات به‌صورت متن مخفی نمایش داده می‌شوند.

## بازگشت به قاصدک در محل کار

```powershell
[Environment]::SetEnvironmentVariable("SMS_DELIVERY_MODE", "ghasedak", "User")
$env:SMS_DELIVERY_MODE = "ghasedak"
```

سپس Django و Celery Worker را Restart کنید.

## امنیت و رفتار

- مقدار پیش‌فرض `ghasedak` است؛ هیچ چیز به‌صورت خودکار به حالت داخلی تغییر نمی‌کند.
- `internal` در `DEBUG=False` با `ImproperlyConfigured` متوقف می‌شود.
- تمام مسیرهای فعلی OTP وکیل/کارآموز، بازیابی رمز کارمند، کد پیگیری، رد درخواست و عودت درخواست از همین انتخابگر استفاده می‌کنند.
- در حالت داخلی شناسه `LOCAL-<id>` به Outbox برمی‌گردد؛ وضعیت `sent` در Outbox فقط به معنی ثبت موفق در صندوق توسعه است، نه تحویل به تلفن همراه.
- مدل صندوق فقط خواندنی است، حذف/ویرایش از Admin مجاز نیست و تنها Superuser آن را می‌بیند.
- این قابلیت برای توسعه و آزمایش است؛ آن را به عنوان سرویس پیامکی Production استفاده نکنید.
