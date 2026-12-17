# پالایش Indexهای دبیرخانه — نسخه ۱

این بسته تصمیم‌های بنچمارک V3 را به مدل‌های Django و Migration تبدیل می‌کند.

## تصمیم‌ها

- حفظ `sec_wf_prev_actor_idx`؛ در ۱۰۰هزار ردیف، کوئری آخرین اقدام مرحله از 0.133ms به 0.008ms رسید.
- حفظ `sec_del_unit_sort_idx`؛ کارتابل واحد از 0.212ms به 0.021ms رسید.
- حذف `sec_del_user_sort_idx`؛ در Queryهای شخصی و ابلاغ به وکیل استفاده نشد و بهبود قابل اندازه‌گیری نشان نداد.
- حذف `sec_event_del_time_idx`؛ Query تاریخچه همچنان از Index تک‌ستونی FK استفاده کرد و زمان اجرا تغییر نکرد.
- حفظ `onreq_assoc_recent_idx`؛ تاریخچه درخواست و صف اقدام بهبود قابل توجه داشتند.
- حفظ `onreq_assign_recent_idx`؛ صف اختصاصی مسئول پذیرش از 0.356ms به 0.067ms رسید؛ برای scope ترکیبی نیز نتیجه نزدیک/کمی بهتر بود.
- تبدیل `onreq_event_latest_idx` چهارستونی به `onreq_evt_req_type_idx` دو ستونی؛ Queryهای واقعی پروژه برای رویداد معلق بر اساس `online_request` و `event_type` فیلتر می‌کنند، نه مرتب‌سازی زمانی.

## نصب

از ریشه پروژه، کنار `manage.py`:

```powershell
python .\hmb_index_refinement_v1\install_index_refinement.py
```

نصاب SHA-256 دو فایل مدل را با snapshot مبنا مقایسه می‌کند. در صورت Source Drift یا وجود Migration 0031، بدون نوشتن فایل متوقف می‌شود. از فایل‌های تغییرکرده نسخه پشتیبان می‌گیرد.

## بررسی قبل از Migration

```powershell
python -m compileall -q .\apps\secretariat
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py sqlmigrate secretariat 0031
python manage.py migrate --plan
```

خروجی `makemigrations --check --dry-run` باید `No changes detected` باشد.

## اعمال Migration

پس از تأیید بررسی‌ها:

```powershell
python manage.py migrate secretariat 0031
```

این Migration دو Index کم‌اثر را حذف می‌کند و Index رویداد درخواست را باریک‌تر می‌سازد. هیچ داده‌ای حذف یا تغییر نمی‌کند.

## راستی‌آزمایی

```powershell
python manage.py showmigrations secretariat
```

Indexهای مورد انتظار: `sec_wf_prev_actor_idx`, `sec_del_unit_sort_idx`, `onreq_assoc_recent_idx`, `onreq_assign_recent_idx`, `onreq_evt_req_type_idx`.

نام‌های حذف‌شده: `sec_del_user_sort_idx`, `sec_event_del_time_idx`, `onreq_event_latest_idx`.
