# اصلاح پل Push به Toast صفحه کارمند – V2

## علت اصلاح

نسخه قبلی Service Worker فقط یک `WindowClient` را بر اساس `visibilityState` و `focused` انتخاب می‌کرد. در مرورگرهایی که چند تب یا پنجره PWA دارند، ممکن بود Push به پنجره دیگری فرستاده شود و صفحه کارتابل کارمند پیام را نگیرد.

نسخه V2 پیام امن `HMB_PUSH_RECEIVED` را به همه پنجره‌های هم‌مبدأ می‌فرستد. هر صفحه فقط وقتی قابل مشاهده باشد Toast را نشان می‌دهد؛ پیام صفحات پس‌زمینه حداکثر دو دقیقه نگه داشته می‌شود. شناسه اعلان در `localStorage` فقط برای جلوگیری از نمایش تکراری بین تب‌ها ذخیره می‌شود؛ متن یا اطلاعات نامه ذخیره نمی‌شود.

## نصب

1. محتویات ZIP را در پوشه‌ای به نام `pwa_inapp_toast_bridge_v2` کنار `manage.py` استخراج کنید.
2. از ریشه پروژه اجرا کنید:

```powershell
python .\pwa_inapp_toast_bridge_v2\install_in_app_toast_bridge_v2.py
```

3. سپس:

```powershell
python manage.py check
python manage.py collectstatic --noinput
```

4. Django را متوقف و دوباره اجرا کنید. Celery و Beat تغییر نکرده‌اند و نیازی به Restart ندارند.
5. صفحه کارتابل کارمند را با `Ctrl + Shift + R` بارگذاری کنید.

## تست

در Console صفحه کارمند باید این لاگ را هنگام شروع ببینید:

```text
[HMB PWA] In-app toast listener ready bridge-v2
```

پس از ارسال Push واقعی:

```text
[HMB PWA] Page received push relay
```

در Console پنجره Inspect مربوط به Service Worker:

```text
[HMB PWA] Relaying push to page clients
```

برای ارسال آزمایشی:

```powershell
python manage.py send_webpush_test --username rashedi
```

این اصلاح Migration ندارد و به مدل‌ها، Outbox، پیامک یا گردش نامه دست نمی‌زند.
