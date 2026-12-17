# اصلاح تست‌های وابسته به محیط و دادهٔ پایه

این بسته فقط سه فایل تست را تغییر می‌دهد؛ هیچ کد عملیاتی/Production، تنظیمات، دیتابیس یا Migration تغییر نمی‌کند.

## تغییرها

1. `apps/accounts/test_staff_lawyer_management.py`
   یک کانون فعال آزمایشی در setUp ایجاد می‌شود. واردسازی پروفایل عضو به کانون فعال نیاز دارد و تست نباید پایگاه دادهٔ بدون کانون را به‌عنوان محیط معتبر واردسازی فرض کند.

2. `apps/secretariat/test_online_request_returned_sms.py`
   تست‌های قرارداد واقعی درگاه قاصدک صراحتاً `SMS_DELIVERY_MODE="ghasedak"` را override می‌کنند تا متغیر محیطی توسعه (`internal`) نتیجهٔ تست مسیر Provider را تغییر ندهد.

3. `apps/secretariat/test_online_request_notifications.py`
   دو تست تاریخچهٔ انتصاب از `SimpleTestCase` به `TestCase` تبدیل شده و به‌جای Mock کردن متد Manager، رکوردهای واقعی انتصاب جدید و قدیمی را در دیتابیس تست می‌سازند. این تست‌ها اکنون semantics واقعی fallback را می‌سنجند.

## نصب

از ریشهٔ پروژه، کنار `manage.py`:

```powershell
Expand-Archive -LiteralPath .\hmb_failed_tests_test_fixes_v1.zip -DestinationPath . -Force
python .\hmb_failed_tests_test_fixes_v1\install_test_fixes.py
```

نصاب هر سه فایل را پیش از هر نوشتن با SHA-256 تطبیق می‌دهد. در صورت تفاوت نسخه، کامل متوقف می‌شود. از فایل‌های قبلی Backup می‌گیرد و Migration اجرا نمی‌کند.

## تست پس از نصب

```powershell
python manage.py test apps.accounts.test_staff_lawyer_management apps.secretariat.test_online_request_returned_sms apps.secretariat.test_online_request_notifications
```

سپس کل مجموعه:

```powershell
python manage.py test apps.accounts apps.members apps.organizations apps.secretariat
```

این بسته هنوز روی محیط محلی پروژه اجرا نشده است؛ نتیجهٔ نهایی را باید از تست‌های محیط خود پروژه گرفت.
