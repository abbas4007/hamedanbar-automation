# اصلاح واقعی اعلان جمع‌وجور و آیکون PWA - نسخه ۷

این نسخه یک ایراد نسخه قبل را هم اصلاح می‌کند: در پروژه، manifest واقعی از تابع `manifest` در `apps/secretariat/pwa_views.py` ساخته می‌شود؛ تغییر فایل استاتیک `manifest.webmanifest` به‌تنهایی آیکون نصب‌شده را عوض نمی‌کند.

## نصب

1. پوشه `pwa_compact_notification` را کنار `manage.py` استخراج کنید.
2. از ریشه پروژه اجرا کنید:

```powershell
python .\pwa_compact_notification\install_pwa_compact_notification.py
python manage.py check
python manage.py collectstatic --noinput
```

3. Django را Restart کنید.
4. در مرورگر، صفحه را باز نگه دارید و در Console اجرا کنید:

```javascript
const reg = await navigator.serviceWorker.getRegistration('/');
await reg.update();
const channel = new MessageChannel();
const version = await new Promise((resolve) => {
  channel.port1.onmessage = (event) => resolve(event.data?.version || 'unknown');
  reg.active.postMessage({ type: 'HMB_PWA_GET_VERSION' }, [channel.port2]);
  setTimeout(() => resolve('timeout'), 1500);
});
console.log({ activeVersion: version, waiting: !!reg.waiting, installing: !!reg.installing });
```

اگر `activeVersion` هنوز نسخه قدیمی بود، تب‌های دیگر همین سامانه را ببندید، صفحه را یک بار Refresh کنید و دوباره نسخه را بررسی کنید. نسخه فعال باید `2026-12-08-compact-v7` باشد.

برای تازه‌شدن آیکون برنامه نصب‌شده، بعد از تأیید manifest جدید ممکن است لازم باشد برنامه PWA را از ویندوز حذف و دوباره نصب کنید؛ کش آیکون نصب‌شده تحت کنترل مرورگر/سیستم‌عامل است.

## ظاهر اعلان بومی

این نسخه تصویر بزرگ و دکمه عملیاتی را حذف می‌کند، عنوان را ثابت و کوتاه نگه می‌دارد، متن رویداد را به ۷۶ نویسه محدود می‌کند و `requireInteraction` را خاموش می‌کند. اندازه پیکسلی Toast، فونت واقعی و تراز Justify در اعلان Native توسط Windows/Android/iOS تعیین می‌شود و Web Notifications API امکان CSS، font-family یا text-align را ارائه نمی‌کند. تنظیم `lang=fa-IR` و `dir=rtl` فقط زبان و جهت را اعلام می‌کند؛ برای فونت فارسی، سیستم‌عامل باید فونت فارسی داشته باشد.

اگر طرح کاملاً سفارشی با فونت فارسی و justify لازم است، فقط می‌توان آن را به شکل Toast داخل خود صفحه وب ساخت؛ وقتی برنامه بسته است، بنر Native قابل CSS نیست.

این بسته Migration ندارد و منطق Celery، صف Push، گردش نامه و پیامک را تغییر نمی‌دهد.
