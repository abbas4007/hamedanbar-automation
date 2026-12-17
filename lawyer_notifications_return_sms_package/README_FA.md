# فعال‌سازی اعلان و Push برای وکلا + پیامک عودت درخواست

این بسته برای پروژه‌ای است که لایه اعلان/PWA، پل Toast V2، پیامک رد درخواست و درگاه هماهنگ‌شده قاصدک روی آن نصب شده‌اند.

## چه اضافه می‌شود؟

### ۱) اعلان وکیل و کارآموز

- پنل اصلی `members/lawyer_portal_base.html` به Manifest و کنترل فعال‌سازی Push متصل می‌شود.
- فایل `pwa.js` همان Service Worker و VAPID فعلی پروژه را ثبت می‌کند؛ کلید جدید ساخته نمی‌شود.
- Toast V2 موجود در پنل وکیل استفاده می‌شود؛ سیستم اعلان موازی یا مدل اعلان جداگانه ساخته نمی‌شود.
- تمام `MemberNotification`های جدید از مسیر سیگنال موجود به Web Push وصل می‌شوند.
- وضعیت `RETURNED` نیز یک `MemberNotification` پایدار برای صاحب درخواست ایجاد می‌کند؛ سیگنال موجود، Push و Toast را ارسال می‌کند. کلید یکتا به شناسه رویداد عودت وابسته است تا عودت مجدد همان درخواست نیز اعلان تازه بسازد.

### ۲) پیامک عودت درخواست

- بعد از عودت درخواست برای رفع نقص، یک Outbox مستقل و پایدار برای همان رویداد `OnlineRequestEvent.Type.RETURNED` ساخته می‌شود.
- کلید یکتا بر مبنای رویداد عودت است؛ بنابراین اگر یک درخواست پس از اصلاح دوباره عودت شود، رویداد و پیامک مستقل خودش را خواهد داشت.
- پیامک فقط به وکیل/کارآموز صاحب درخواست و با شماره موبایل معتبر ارسال می‌شود.
- متن پیامک فقط عنوان عودت، کد پیگیری و راهنمای مراجعه به سامانه را دارد؛ علت رفع نقص یا محتوای خصوصی درخواست در SMS قرار نمی‌گیرد.
- ارسال از همان درگاه قاصدک V2 و همان `GHASEDAK_API_KEY` و `GHASEDAK_SENDER_NUMBER` موجود استفاده می‌کند.
- ارسال پس از Commit تراکنش و توسط Celery انجام می‌شود.
- خطاهای قطعی `FAILED` و خطاهای با نتیجه مبهم `UNKNOWN` می‌شوند. وضعیت مبهم خودکار دوباره ارسال نمی‌شود تا پیامک تکراری تولید نشود.
- Beat، Outboxهای Pending را در صورت قطع موقت Redis دوباره صف‌بندی می‌کند.

## نصب

1. ZIP را کنار `manage.py` استخراج کنید.
2. از ریشه پروژه، در PowerShell و با Virtualenv فعال اجرا کنید:

```powershell
python .\lawyer_notifications_return_sms_package\install_lawyer_notifications_return_sms.py
```

اسکریپت قبل از تغییر، وجود زیرساخت قبلی را کنترل و از فایل‌های تغییرکرده نسخه پشتیبان می‌گیرد. دو Migration را جداگانه و بر اساس آخرین شماره هر اپ می‌سازد: یکی برای Outbox پیامک در دبیرخانه و یکی برای گزینه جدید `MemberNotification.Kind`.

3. بررسی و Migration:

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate
python manage.py test apps.secretariat.test_online_request_returned_sms
python manage.py test apps.secretariat.test_online_request_corrections
python manage.py collectstatic --noinput
```

4. Django، Celery Worker و Celery Beat را Restart کنید. Redis روشن بماند. VAPID یا تنظیمات پیامک را دوباره تولید نکنید.

## راه‌اندازی اعلان برای وکیل/کارآموز

- وکیل وارد پنل خودش شود.
- در نوار پایین صفحه، کنترل PWA را برای نصب/فعال‌سازی اعلان می‌بیند.
- روی «فعال‌سازی اعلان‌ها» کلیک کند و مجوز مرورگر را Allow کند.
- برای هر مرورگر/دستگاه باید یک‌بار جداگانه انجام شود.

## تست پیامک عودت

با یک درخواست آزمایشی که در وضعیت «در حال بررسی» است، از پنل دبیرخانه گزینه «عودت برای رفع نقص» را اجرا کنید. پس از Commit، Outbox ایجاد و به Celery ارسال می‌شود.

برای مشاهده وضعیت آخرین Outboxها:

```powershell
python manage.py shell -c "from apps.secretariat.online_request_returned_sms_outbox_models import OnlineRequestReturnedSMSOutbox as O; print(list(O.objects.order_by('-pk').values('id','tracking_code','status','attempt_count','provider_message_id','last_error')[:10]))"
```

مقادیر اصلی وضعیت: `pending`, `sending`, `sent`, `failed`, `unknown`.

## نکات مهم

- پیامک ثبت اولیه و پیامک رد درخواست فعلی دست‌نخورده باقی می‌مانند.
- برای عودت، یک پیامک جدید با متن مستقل ارسال می‌شود.
- این بسته سرویس Push را عوض نمی‌کند؛ اشتراک‌های دستگاه قبلی باقی می‌مانند.
- روی محیط توسعه با `localhost` می‌توان Push را آزمایش کرد؛ برای دستگاه موبایل یا استفاده واقعی، دامنه قابل دسترس HTTPS لازم است.
- پیامک واقعی فقط پس از اجرای Worker و با تنظیمات فعال درگاه قاصدک ارسال می‌شود.
