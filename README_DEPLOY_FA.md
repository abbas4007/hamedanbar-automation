# استقرار تولیدی سامانه همدان‌بار — V2

این نسخه بر اساس ZIP سورس پروژه تهیه شده و چهار تصمیم قطعی دارد: **بدون ClamAV**، سیاست صریح و محافظه‌کارانه Cache، جداسازی تنظیمات Production از Development، و فشرده‌سازی ZIP در محل ذخیره فایل‌های خصوصی فقط وقتی واقعاً حجم را کم کند.

## ۱. تفاوت‌های V2 با V1

- سرویس و Volume مربوط به ClamAV کاملاً از Docker Compose حذف شده‌اند. Django نیز با `CLAMAV_ENABLED=False` و `CLAMAV_REQUIRED=False` اجرا می‌شود؛ هیچ اتصال یا انتظار برای ClamAV وجود ندارد.
- اعتبارسنجی ساختاری فایل‌ها حذف نشده است: پسوند و امضای واقعی فایل، حجم، ساختار PDF، تصویر و کانتینرهای Office همچنان بررسی می‌شوند. این موارد جایگزین تشخیص بدافزار نیستند؛ با حذف آنتی‌ویروس، فایل مخربِ دارای ساختار معتبر ممکن است شناسایی نشود.
- Redis اضافی برای Cache برنامه حذف شده است؛ چون در سورس بررسی‌شده هیچ View یا Query از Cache برنامه استفاده نمی‌کند. یک Redis فقط برای شمارنده‌های امنیتی و محدودسازی ورود/OTP باقی می‌ماند و Redis دوم مخصوص صف Celery است.
- هیچ View یا پاسخ پویا Cache نمی‌شود. Middleware تولیدی پاسخ‌های Django را به‌صورت `private, no-store` علامت‌گذاری می‌کند، مگر اینکه یک View در آینده آگاهانه `Cache-Control: public` تنظیم کند. Static در Nginx یک روز Cache می‌شود.
- یک ماژول Storage اضافه شده که نام منطقی فایل را در دیتابیس بدون تغییر نگه می‌دارد. فقط PDFهای بزرگ‌تر از ۱۲۸ کیلوبایت کاندید فشرده‌سازی سریع DEFLATE سطح ۱ هستند و فقط وقتی حداقل ۲۵۶ بایت و ۲٪ صرفه‌جویی به‌دست بیاید، در دیسک به‌شکل ZIP ذخیره می‌شوند؛ در غیر این صورت فایل خام می‌ماند.
- Storage هر دو حالت را می‌خواند: فایل‌های خام قدیمی و فایل‌های ZIP جدید. بنابراین فایل‌های موجود نیازی به تبدیل فوری ندارند و Migration دیتابیس لازم نیست.
- `hmdbareblagh.settings` و فایل `manage.py` دست‌نخورده می‌مانند. تنظیمات Production فقط داخل `hmdbareblagh.production` است. یک Overlay اختیاری Development نیز اضافه می‌شود که ZIP-at-rest و SSL redirect را خاموش می‌کند.

## ۲. تصمیم نهایی درباره Cache در Viewها

بررسی کد موجود نشان داد Cache فعلی برنامه عمدتاً برای محدودسازی ورود کارکنان، OTP و بازیابی رمز است (`apps/accounts/rate_limits.py` و `staff_password_reset_views.py`). از `cache_page` یا Cache داده‌ای در Viewهای اصلی استفاده نشده است.

| بخش/Viewها | تصمیم | دلیل |
|---|---|---|
| ورود، OTP، بازیابی رمز | فقط Cache شمارنده امنیتی در Redis `default`؛ بدون Cache پاسخ | شمارنده باید بین Workerها مشترک باشد؛ پاسخ شامل نشست/توکن است |
| پنل مدیریت کارکنان، کاربران و مجوزها | بدون Cache پاسخ و QuerySet کاربرمحور | دسترسی و انتساب ممکن است تغییر کند |
| پروفایل و پنل وکیل/کارآموز، تصویر پروفایل | بدون Cache پاسخ | اطلاعات شخصی و وابسته به کاربر |
| درخواست‌های آنلاین، اصلاح و پیوست‌ها | بدون Cache پاسخ/فایل | اطلاعات خصوصی و کنترل مالکیت |
| کارتابل، نامه، ارجاع، گردش کار، تاریخچه و بایگانی | بدون Cache پاسخ یا QuerySet دسترسی‌محور | وضعیت و مجوزها لحظه‌ای و واحدمحورند |
| داشبوردها، گزارش‌ها و خروجی Excel/PDF | بدون Cache در نسخه فعلی | به نقش، واحد، بازه زمانی و اطلاعات زنده وابسته‌اند |
| گزارش رویدادهای Audit | بدون Cache | باید اطلاعات قابل اتکا و به‌روز نشان دهد |
| CSS، JavaScript، فونت و Static | Nginx با Cache-Control یک‌روزه و gzip | محتوای نسخه فعلی و غیرشخصی |

**پس لازم نیست در همه Viewها تغییری بدهیم.** برای نسخه فعلی هیچ Decorator از نوع `cache_page` اضافه نشده است. پاسخ‌های پویا در Production به‌صورت پیش‌فرض `private, no-store` هستند و Nginx نیز `proxy_cache off` دارد. این تصمیم مانع نشت محتوای کاربر/واحد دیگر و نمایش وضعیت کهنه می‌شود.

برای افزایش سرعت دیتابیس، مسیر درست در این سامانه به‌ترتیب این است: Queryهای پرهزینه با لاگ زمان و `EXPLAIN ANALYZE` مشخص شوند؛ سپس `select_related`، `prefetch_related`، صفحه‌بندی و Index اصلاح شود. فقط داده مرجعِ واقعاً مشترک و کم‌تغییر که مالک/واحد/مجوز در آن دخیل نیست، در آینده می‌تواند Cache داده‌ای مجزا بگیرد. در سورس فعلی موردی را با شواهد کافی برای فعال‌کردن Cache View انتخاب نکردم.

## ۳. ZIP-at-rest برای فایل‌های آپلودی

تمام FileFieldهای فایل خصوصیِ موجود در سورس از دو Storage استفاده می‌کنند:

- `apps.members.private_storage.PrivateMemberProfileStorage`
- `apps.secretariat.private_storage.PrivateOnlineRequestStorage`

هر دو به `ZipAtRestStorageMixin` مجهز می‌شوند. این کار بدون تغییر نام کلاس Storage و بدون Migration انجام می‌شود.

رفتار ذخیره‌سازی:

1. فقط PDFهای بزرگ‌تر از ۱۲۸ کیلوبایت آزمایش می‌شوند؛ فشرده‌سازی با DEFLATE سطح ۱ انجام می‌شود تا سربار CPU محدود بماند. تصاویر PNG/JPG و فرمت‌های Office مثل DOCX/XLSX که خودشان فشرده‌اند اصلاً وارد مرحله فشرده‌سازی نمی‌شوند.
2. اگر ZIP حداقل ۲۵۶ بایت و حداقل ۲٪ از فایل اصلی کوچک‌تر شد، فقط ZIP روی Volume خصوصی ذخیره می‌شود.
3. در نسخه فعلی، فقط PDF ممکن است ZIP شود؛ JPG/JPEG/PNG، DOCX/XLSX و سایر فرمت‌های از قبل فشرده‌شده برای جلوگیری از مصرف CPU اضافه، دوباره فشرده نمی‌شوند. این تصمیم با Allowlist فعلی بارگذاری کانون هماهنگ است.
4. نام اصلی منطقی در دیتابیس و نام دانلودی کاربر تغییر نمی‌کند. `storage.open()` محتوای اصلی را از ZIP به‌صورت stream باز می‌کند.
5. `storage.size()` اندازه اصلی فایل را برمی‌گرداند؛ `delete()` هر دو حالت خام و ZIP را پوشش می‌دهد.
6. فایل‌های خام فعلی بدون تغییر باقی می‌مانند و همچنان قابل خواندن‌اند. فقط ذخیره‌های جدید، پس از فعال بودن تنظیم، وارد این سیاست می‌شوند.

فشرده‌سازی ZIP رمزنگاری نیست. محرمانگی همچنان با Volume خصوصی، مجوزهای فایل 0600/دایرکتوری 0700، عدم ارائه URL عمومی و View دانلود احراز هویت‌شده تأمین می‌شود.

تنظیم Production:

```env
PRIVATE_MEDIA_ZIP_AT_REST=1
```

برای خاموش‌کردن موقت:

```env
PRIVATE_MEDIA_ZIP_AT_REST=0
```

در حالت Development مقدار پیش‌فرض False است و فایل‌ها مثل قبل خام ذخیره می‌شوند. Reader در هر دو حالت فایل‌های قدیمی و ZIPهای موجود را می‌خواند.

**محدودیت:** این قابلیت فقط Storageهای خصوصی فعلی را پوشش می‌دهد. اگر در آینده یک FileField جدید با `default_storage` یا Storage دیگری ساخته شد، برای ZIP-at-rest باید آن Storage نیز به‌صورت آگاهانه از این Mixin استفاده کند.

## ۴. Production و Development از هم جدا هستند

- `manage.py` همچنان `hmdbareblagh.settings` را به‌صورت پیش‌فرض استفاده می‌کند؛ فایل مدیریت و تنظیمات اصلی توسعه تغییر نمی‌کنند.
- Docker Compose تولیدی، `DJANGO_SETTINGS_MODULE=hmdbareblagh.production` را به کانتینرها می‌دهد.
- فایل `hmdbareblagh/development.py` فقط یک گزینه اختیاری است؛ به `.settings` فعلی import می‌کند، `DEBUG=True`، اسکنر ClamAV غیرفعال، ZIP-at-rest خاموش و SSL redirect خاموش دارد.
- برای توسعه عادی نیازی به تنظیم متغیر جدید نیست. برای انتخاب صریح Overlay توسعه در PowerShell:

```powershell
$env:DJANGO_SETTINGS_MODULE = "hmdbareblagh.development"
python manage.py check
Remove-Item Env:DJANGO_SETTINGS_MODULE
```

- نصب V2 فایل `settings.py` یا `manage.py` را بازنویسی نمی‌کند. بنابراین توسعه محلی/فعلی به `.env.production`، Redis تولیدی، دامنه و MaxMind وابسته نمی‌شود.

## ۵. معماری و امنیت استقرار

- PostgreSQL 15 با Volume دائمی و بدون Port عمومی.
- دو Redis مستقل: امنیت/OTP با `noeviction` و Celery broker با AOF و `noeviction`.
- کانتینر به‌روزرسانی GeoIP در شبکه مستقل قرار دارد و به شبکه PostgreSQL/Redis دسترسی ندارد؛ Nginx فقط فایل دیتابیس کشور را از Volume مشترک می‌خواند.
- Gunicorn روی شبکه داخلی Docker، بدون انتشار Port 8000 روی میزبان.
- محدودیت درخواست Nginx برابر ۲۱۰ مگابایت است تا سقف فعلی ۱۰ پیوست ۲۰ مگابایتی دبیرخانه به‌همراه سربار multipart پیش از رسیدن به Django رد نشود؛ محدودیت هر فایل و تعداد فایل همچنان در خود Django اعمال می‌شود.
- Nginx تنها نقطه ورودی عمومی روی 80/443، TLS، GeoIP2، gzip و Static Cache.
- فقط IP با GeoIP کشور `IR` از مسیرهای اصلی عبور می‌کند؛ IP ناشناخته یا غیرایرانی مسدود می‌شود.
- Volumeهای `private_media` و `media_data` بین سرویس‌های لازم مشترک‌اند؛ مسیر `/media/` عمومی نشده است.
- ClamAV نصب، اجرا یا وابستگی سرویس نیست.

GeoIP VPN را به‌صورت فنی تشخیص نمی‌دهد؛ کشور IP خروجی را بررسی می‌کند. VPN با خروجی غیرایرانی مسدود می‌شود، اما VPN با خروجی ایران ممکن است عبور کند. این سیاست کاربران واقعی خارج از ایران را نیز مسدود می‌کند. اگر CDN یا Proxy جلوی Nginx قرار گرفت، باید Real-IP فقط برای Proxyهای قابل اعتماد تنظیم شود.

## ۶. نصب V2

ZIP را در پوشه موقت خارج از پروژه استخراج کنید؛ سپس PowerShell را در همان پوشه باز کنید:

```powershell
python .\install_production_deploy_v2.py "C:\Users\hmdbar\PycharmProjects\hmdbareblagh"
```

مسیر را مطابق محل واقعی پروژه تغییر دهید. نصب‌کننده:

- وجود `manage.py`، `hmdbareblagh/settings.py`، `wsgi.py` و دو Storage مورد انتظار را بررسی می‌کند.
- تنظیمات Production نسخه V1 همین بسته را با Backup به V2 ارتقا می‌دهد.
- اگر فایل تنظیمات یا Storage با ساختار ناشناخته پیدا کند، قبل از تغییر متوقف می‌شود.
- از فایل‌های جایگزین‌شده در `.patch-backups/production_deploy_v2_<timestamp>` نسخه پشتیبان می‌گیرد.
- فایل `.env.production` واقعی را دست نمی‌زند؛ فقط نمونه `.env.production.example` را نصب می‌کند.

## ۷. آماده‌سازی محیط تولید

```powershell
Copy-Item .\.env.production.example .\.env.production
Copy-Item .\deploy\secrets\maxmind_account_id.txt.example .\deploy\secrets\maxmind_account_id.txt
Copy-Item .\deploy\secrets\maxmind_license_key.txt.example .\deploy\secrets\maxmind_license_key.txt
Copy-Item .\deploy\secrets\webpush_vapid_private.pem.example .\deploy\secrets\webpush_vapid_private.pem
```

`.env.production` را با دامنه و رمزهای قوی و مستقل تکمیل کنید. مقدارها را در Git نگذارید. فایل‌های MaxMind برای GeoIP2 لازم‌اند؛ فایل کلید VAPID فقط Placeholder است تا زمان پیکربندی Push. اگر Push غیرفعال است مقادیر عمومی و Subject خالی بمانند.

پیش از ساخت، پیکربندی را بررسی کنید:

```powershell
docker compose --env-file .env.production -f docker-compose.production.yml config
docker compose --env-file .env.production -f docker-compose.production.yml build
```

سپس سرویس‌های داده‌ای را بالا بیاورید:

```powershell
docker compose --env-file .env.production -f docker-compose.production.yml up -d db redis-cache redis-broker geoipupdate
```

Migration و Static:

```powershell
docker compose --env-file .env.production -f docker-compose.production.yml run --rm web python manage.py migrate --noinput
docker compose --env-file .env.production -f docker-compose.production.yml run --rm web python manage.py collectstatic --noinput
```

وب و Celery و Nginx:

```powershell
docker compose --env-file .env.production -f docker-compose.production.yml up -d web celery-worker celery-beat nginx
```

برای صدور گواهی اولیه، ابتدا مطمئن شوید DNS دامنه به IP سرور اشاره می‌کند و پورت 80 از اینترنت در دسترس است. Nginx در حالت bootstrap فقط مسیر ACME را سرو می‌کند و مسیر برنامه را 503 می‌دهد. سپس ایمیل واقعی خود را جایگزین کنید:

```powershell
docker compose --env-file .env.production -f docker-compose.production.yml --profile tls-tools run --rm certbot certonly --webroot -w /var/www/certbot -d bar.example.ir --email admin@example.ir --agree-tos --no-eff-email
docker compose --env-file .env.production -f docker-compose.production.yml restart nginx
```

در دستور بالا `bar.example.ir` باید دقیقاً با مقدار `DOMAIN` در `.env.production` یکسان باشد. برای تمدید دوره‌ای، همین سرویس را با دستور `certbot renew --webroot -w /var/www/certbot` اجرا و بعد از تمدید موفق Nginx را restart کنید؛ اجرای زمان‌بندی‌شده آن را با Task Scheduler ویندوز یا cron سرور تنظیم کنید.

## ۸. تست‌های پس از نصب

در محیط توسعه فعلی:

```powershell
python manage.py test apps.members.test_private_zip_storage_v2
python manage.py test apps.members.test_private_storage
python manage.py test apps.secretariat.test_file_validation
python manage.py check
python manage.py makemigrations --check --dry-run
```

تست اعتبارسنجی فایل، ساختار و امضای واقعی فایل را بررسی می‌کند؛ سرویس یا اتصال ClamAV در این نسخه وجود ندارد.

در محیط Docker:

```powershell
docker compose --env-file .env.production -f docker-compose.production.yml exec web python manage.py check --deploy
docker compose --env-file .env.production -f docker-compose.production.yml exec nginx nginx -t
docker compose --env-file .env.production -f docker-compose.production.yml ps
```

## ۹. نکته انتقال و Backup

این بسته خودش دیتابیس فعلی را از SQLite/محیط فعلی به PostgreSQL جدید منتقل نمی‌کند. قبل از Cutover باید Backup دیتابیس و Volume فایل‌ها تهیه و انتقال داده به‌صورت جداگانه تست شود.

فایل‌های قدیمی private media همچنان خام خواهند بود؛ فایل‌های جدید فقط در صورت صرفه‌جویی ZIP می‌شوند. برای Backup باید کل Volume `private_media` را حفظ کنید. نام منطقی رکوردهای دیتابیس همچنان با فایل‌های واقعی در Storage منطبق است.

## ۱۰. دامنه بررسی این بسته

ZIP سورس بررسی‌شده شامل `apps/`، `manage.py` و `requirements.txt` بود، اما پوشه تنظیمات اصلی `hmdbareblagh/` همراه ZIP نبود. بنابراین نصب‌کننده فقط کنار تنظیمات واقعی پروژه فایل‌های overlay را قرار می‌دهد و `settings.py` موجود را بازنویسی نمی‌کند.

در محیط فعلی، Docker Engine و Django نصب‌شده برای اجرای `docker compose build` و تست واقعی Django در دسترس نبودند. ساختار Python با `py_compile`، Compose با parser YAML، ساختار ZIP، نصب‌کننده و قواعد متنی patch بررسی می‌شوند؛ ولی پیش از استقرار واقعی باید دستورات بخش‌های ۶ تا ۸ روی رایانه/سرور شما اجرا شوند.
