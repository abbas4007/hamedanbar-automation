# بسته یکپارچه اعلان کارکنان و PWA سامانه ابلاغ

این بسته برای نسخه‌ای ساخته شده که در فایل‌های پیوست‌شده دیده شد و migration فعلی رد درخواست آن `secretariat.0026_onlinerequestrejectionsmsoutbox` است.

## چه اضافه می‌شود؟

- اعلان پایدار کارکنان برای رویدادهای `DeliveryEvent`؛ شامل ایجاد/ارجاع، تخصیص، دریافت، مشاهده، دانلود پیوست، شروع رسیدگی، عودت، مختومه‌سازی، لغو و ویرایش.
- دریافت اعلان برای کارکنان فعال واحد گیرنده و کارمند گیرنده مستقیم؛ عامل رویداد اعلانِ عمل خودش را دریافت نمی‌کند. فرستنده/ارجاع‌دهنده نیز از رویدادهای بعدی مطلع می‌شود. در ارجاع محرمانه، محدوده اعلان به گیرنده‌های مجاز و مدیر واحد/مدیر داخلی محدود است و فرستنده به‌صورت خودکار اضافه نمی‌شود.
- رویدادهای جدید از طریق همان `MemberNotification` و `SecretariatNotification` فعلی به Push هم وصل می‌شوند؛ مدل‌های فعلی حذف یا جایگزین نمی‌شوند.
- PWA قابل نصب با Manifest و Service Worker در scope ریشه.
- Web Push با رضایت صریح کاربر، ثبت چند دستگاه برای هر کاربر، کلیدهای VAPID و صف پایدار Celery.
- Service Worker عمداً هیچ صفحه یا درخواست HTTP را Cache نمی‌کند؛ نامه‌ها، کارتابل، API و پیوست‌ها آفلاین Cache نخواهند شد. صفحه مرکز اعلان کارکنان نیز با کنترل دسترسی فعال کارکنان و سیاست no-cache محافظت می‌شود.
- محتوای نامه، موضوع، علت رد و متن محرمانه در Push روی صفحه قفل ارسال نمی‌شود.
- هیچ مسیر پیامکی جدیدی اضافه نمی‌شود. OTP، پیامک کد پیگیری و پیامک رد درخواست قبلی حفظ می‌شوند.

## نصب

1. ZIP را در ریشه پروژه، کنار `manage.py` استخراج کنید.
2. PowerShell را در همان پوشه و با virtualenv فعال باز کنید.
3. اجرا کنید:

```powershell
python .\install_notification_pwa.py
```

اسکریپت قبل از ویرایش، مسیرها و migration مبنا را کنترل می‌کند و از تمام فایل‌های تغییریافته نسخه پشتیبان می‌گیرد.

4. وابستگی Push را نصب کنید:

```powershell
python -m pip install -r .\requirements-pwa.txt
```

5. بررسی و migration:

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate
python manage.py test apps.secretariat.test_pwa_notifications
python manage.py test apps.secretariat apps.members
python manage.py collectstatic --noinput
```

`collectstatic` برای سرویس‌دهی آیکون‌ها و فایل‌های PWA در Production لازم است.

## پیکربندی VAPID (یک‌بار فقط)

پس از نصب `pywebpush`، کلیدها را بسازید:

```powershell
python manage.py generate_webpush_vapid_keys
```

کلید خصوصی در مسیر `.secrets/webpush-vapid-private.pem` ساخته می‌شود. کلید خصوصی را به Git یا پیام‌رسان ارسال نکنید.

سه مقدار را در تنظیمات محیطی پروژه تنظیم کنید:

```text
WEBPUSH_VAPID_PUBLIC_KEY=<public-key printed by command>
WEBPUSH_VAPID_PRIVATE_KEY_PATH=<absolute path to .secrets/webpush-vapid-private.pem>
WEBPUSH_VAPID_SUBJECT=mailto:<valid-admin-email>
```

مقادیر را داخل `settings.py` به‌صورت ثابت ننویسید. کلید عمومی در کلاینت قابل مشاهده است؛ کلید خصوصی فقط روی سرور بماند.

## راه‌اندازی

Worker، Beat و Redis فعلی پروژه کافی هستند. پس از تغییرات، Worker و Beat را Restart کنید. برای فعال شدن Push، مقدار عمومی VAPID و مسیر فایل خصوصی و Subject را در همان منبع متغیرهای محیطی Django ثبت و سپس Worker و Beat را مجدداً راه‌اندازی کنید.

Push فقط روی HTTPS (یا localhost برای توسعه) قابل فعال‌سازی است. کاربر باید خودش دکمه «فعال‌سازی اعلان‌ها» را بزند و مجوز مرورگر را بدهد. برای نصب PWA نیز مرورگر و سیستم‌عامل باید قابلیت نصب را پشتیبانی کنند. در iOS ممکن است نصب از مسیر Share → Add to Home Screen انجام شود؛ دکمه نصب خودکار در همه مرورگرها ارائه نمی‌شود.

## سیاست پیامک

این بسته هیچ پیامک جدیدی برای ارجاع‌های روزمره ایجاد نمی‌کند. پیامک‌های فعلی OTP، کد پیگیری و رد درخواست دست‌نخورده هستند.

## رفتار امن و محدودیت‌ها

- اعلان داخل سامانه منبع اصلی است؛ Push کانال مکمل است و تحویل Push تضمین‌شده نیست.
- اشتراک Push یک URL capability است؛ فقط endpointهای HTTPS سرویس‌دهندگان شناخته‌شده پذیرفته می‌شوند.
- پاسخ 404/410 سرویس Push باعث غیرفعال‌سازی subscription منقضی می‌شود.
- اعلان‌های Push فقط متن عمومی و مسیر داخلی بازکردن اعلان را دارند.
- PWA نصب‌پذیر است؛ این بسته عمداً قابلیت مشاهده نامه‌ها به‌صورت آفلاین را اضافه نمی‌کند.
- نصب روی Production تنها پس از اجرای تست‌ها و تنظیم HTTPS/VAPID انجام شود.
