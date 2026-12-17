# بستهٔ اصلاحات امنیت و گردش کار دبیرخانه — نسخهٔ تطبیق‌یافته با سورس ارسالی

این بسته بر اساس فایل `hmb_patch_review_sources.zip` که در همین گفت‌وگو ارسال شد بازسازی شده است. برخلاف بستهٔ قبلی، نسخهٔ کامل ۲۲ فایل مبنا همراه بسته نگهداری می‌شود و نصاب SHA-256 هر فایل را قبل از تغییر بررسی می‌کند. اگر فایل محلی با snapshot یا نسخهٔ اصلاح‌شدهٔ همین بسته یکی نباشد، نصاب قبل از هر نوشتنی متوقف می‌شود.

## تغییرات اصلی

### امنیت و مجوزها
- محدودسازی مدیریت User در Django Admin به Superuser.
- محدودسازی OTP و Admin نامه/ارجاع/پیوست/رویداد به مشاهدهٔ Superuser؛ عملیات تغییر این مدل‌ها در Admin غیرفعال است.
- کنترل مرکزی برای جلوگیری از دورزدن گردش فعال از مسیرهای Legacy دریافت، مشاهده، مختومه‌کردن، عودت، ارجاع دستی، تخصیص کارمند و ارسال مستقیم ابلاغیه به عضو.
- استفاده از `OrganizationalAppointment` به‌عنوان منبع مرجع سمت‌های رئیس و مدیر داخلی؛ fallback مدل قدیمی فقط وقتی سابقهٔ جدیدی برای همان سمت/کانون وجود ندارد.
- پشتیبانی محدود و صریح از رئیسِ منصوب‌شده از میان اعضای حرفه‌ای و `PREVIOUS_ACTOR`.
- پاک‌سازی HTML در مرز سرویس ایجاد/ویرایش پیش‌نویس و هنگام رندر ابلاغیهٔ وکیل.
- جلوگیری از تصاحب endpoint اشتراک Push توسط حساب دیگر و محدودکردن لغو به مالک همان Subscription.

### تراکنش و PostgreSQL
- عملیات ثبت/شماره‌گذاری و تغییر تنظیمات، قفل کانون‌محور دارند؛ عملیات معمول هر ارجاع فقط `Letter → WorkflowRun → Delivery → Stage` را قفل می‌کنند تا همهٔ نامه‌های کانون پشت یک قفل مشترک متوقف نشوند.
- قفل چند واحد در ارجاع به ترتیب صعودی شناسهٔ واحد گرفته می‌شود. برای جلوگیری از وارونگی با جابه‌جایی انتساب اصلی کارمند، تابع `transfer_primary_assignment` با تطبیق دقیق fingerprint به ترتیب `Unit → Membership` اصلاح می‌شود.
- استفاده از `select_for_update(of=("self",))` در Queryهای nullable join-sensitive برای قفل‌کردن ردیف اصلی.
- جلوگیری از عملیات روی current delivery ترمینال یا ناسازگار.
- حذف Backfill نوشتنی از مسیر GET کارتابل گردش؛ دادهٔ قدیمی مبهم fail-closed می‌شود.

### کارایی و Indexing
- محدودسازی QuerySet گردش به کانون‌های فعال کاربر.
- گروهی‌کردن خواندن Membership، UnitAssignment، Delegation و آخرین اقدام مرحله.
- اضافه‌شدن `current_delivery` و `letter__origin_unit` به select_related مسیرهای مربوط.
- کاهش خواندن‌های تکراری در همگام‌سازی مسئول پذیرش، با حفظ رویداد و اعلان ASSIGNED/REASSIGNED.
- دو migration افزایشی برای Indexهای ترکیبی تاریخچهٔ اقدام مرحله، مرتب‌سازی کارتابل، تاریخچهٔ Delivery و صف/رویداد درخواست آنلاین.
- Index قدیمی حذف نشده است؛ تصمیم حذف موارد هم‌پوشان بعد از `EXPLAIN (ANALYZE, BUFFERS)` روی PostgreSQL گرفته می‌شود.

## نصب

۱. از پروژه یک Commit یا Backup بگیر.

۲. ZIP را استخراج کن. پوشهٔ `hmb_security_workflow_phase1_rebased_v2` را کنار `manage.py` قرار بده.

۳. از ریشهٔ پروژه در PowerShell اجرا کن:

```powershell
python .\hmb_security_workflow_phase1_rebased_v3\install_security_workflow_phase1.py
```

نصاب ۲۲ فایل موجود را با هش دقیق تطبیق می‌دهد. همچنین فقط تابع `transfer_primary_assignment` در `apps/organizations/services.py` را با fingerprint مستقل بررسی می‌کند و همان تابع را به‌صورت AST-safe به ترتیب قفل `Unit → Membership` اصلاح می‌کند؛ کل فایل سازمانی جایگزین نمی‌شود. اگر fingerprint تابع متفاوت باشد، کل نصب پیش از اولین نوشتن متوقف می‌شود. تمام فایل‌ها پیش‌بررسی و compile می‌شوند، از فایل‌های تغییرکرده نسخهٔ پشتیبان گرفته می‌شود و در صورت شکست تلاش برای بازگردانی انجام می‌شود.

نصاب Migration اجرا نمی‌کند.

## بررسی پس از نصب

ابتدا:

```powershell
python -m compileall -q .\apps
python manage.py check
python manage.py makemigrations --check --dry-run
```

سپس تست‌های متمرکز:

```powershell
python manage.py test apps.secretariat.test_admin_privilege_boundary apps.secretariat.test_workflow_runtime apps.members.test_lawyer_delivery_template_safety apps.secretariat.test_pwa_notifications apps.secretariat.test_online_request_notifications
```

بعد از موفقیت تست‌ها، برنامهٔ migration را بررسی کن:

```powershell
python manage.py migrate --plan
```

دو migration افزایشی `0029_workflowactionlog_latest_actor_index` و `0030_targeted_inbox_and_event_indexes` بعد از migrationهای پایهٔ `0026`، `0027` و `0028` قرار دارند. پس از بررسی plan و موفقیت تست‌ها می‌توانی migration را جداگانه اجرا کنی.

## اعتبارسنجی انجام‌شده در بسته‌سازی

- ۲۲ فایل موجودِ snapshot ارسالی و ۲۲ نسخهٔ بازسازی‌شده به‌صورت بایت‌به‌بایت مبنای مقایسهٔ نصاب قرار گرفتند.
- تمام فایل‌های Python در نسخهٔ بازسازی‌شده و فایل‌های جدید از نظر Syntax کامپایل شدند.
- نصب نصاب در یک کپی آزمایشی از snapshot، و اجرای دوم آن برای idempotency بررسی می‌شود؛ نتایج دقیق در توضیح تحویل ذکر شده‌اند.
- محیط ساخت Django و PostgreSQL واقعی ندارد؛ بنابراین `manage.py check`، تست‌های Django و اجرای Migration روی پایگاه واقعی در اینجا ادعا نمی‌شود.

## خارج از این مرحله

پیکربندی استقرار، پاک‌سازی دوره‌ای متن OTP صندوق توسعه، تست کامل دانلود فایل با حساب‌های متقاطع، بهینه‌سازی نهایی فیلتر محرمانگی و اندازه‌گیری Indexها با دادهٔ واقعی PostgreSQL خارج از این مرحله باقی می‌مانند.
