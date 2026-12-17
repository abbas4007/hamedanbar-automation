# گزارش EXPLAIN ANALYZE کارتابل واقعی

این بسته یک دستور مدیریتی تشخیصی به پروژه اضافه می‌کند تا مسیر واقعی کارتابل یک کارمند را با ORM فعلی اجرا کند، SELECTهای تولیدشده را ثبت کند و برای آن‌ها `EXPLAIN (ANALYZE, BUFFERS, VERBOSE, SETTINGS, FORMAT TEXT)` بگیرد.

## نصب

از ریشه پروژه و در محیط مجازی:

```powershell
Expand-Archive "$env:USERPROFILE\Downloads\hmb_explain_delivery_inbox_v1.zip" -DestinationPath . -Force
python .\hmb_explain_delivery_inbox_v1\install_explain_delivery_inbox.py
```

نصاب بررسی می‌کند نسخه جاری `views.py` شامل پیاده‌سازی `UNION ALL` باشد. فقط فایل فرمان مدیریتی و در صورت نیاز `__init__.py`های بسته management اضافه می‌شوند. فایل پشتیبان در صورت جایگزینی نسخه قبلی نگهداری می‌شود.

## اجرا

ابتدا شناسه یک کارمند فعال را از جدول کاربران بردارید. سپس:

```powershell
python manage.py explain_delivery_inbox --user-id 123 --explain-all-selects
```

به جای `123` شناسه واقعی کارمند را بگذارید. گزارش هم در ترمینال چاپ و هم به صورت فایل در `var\diagnostics` ذخیره می‌شود.

به‌جای شناسه می‌توانید از نام کاربری استفاده کنید: `--username "نام‌کاربری"`. پارامتر `--explain-all-selects` پلن کوئری‌های کمکی مجوز و محرمانگی را هم اضافه می‌کند.

برای سنجش با فیلترهای مشخص:

```powershell
python manage.py explain_delivery_inbox --user-id 123 --query "نامه" --date-from "1405/09/01" --date-to "1405/09/10"
```

پارامترهای اختیاری:

- `--delivery-status pending`
- `--page 2`
- `--output .\inbox-plan.txt`
- `--explain-all-selects` برای گرفتن پلن حتی از SELECTهای کمکی دسترسی/مجوز.

## ایمنی و تفسیر

- فقط PostgreSQL پذیرفته می‌شود.
- مسیر `box=action` را با همان QuerySetها، سیاست محرمانگی، نیمه درخواست‌های برخط و page builder فعلی اجرا می‌کند.
- `EXPLAIN ANALYZE` هر SELECT ثبت‌شده را یک بار دیگر اجرا می‌کند؛ این عملیات فقط خواندنی است و داده یا ایندکس دائمی را تغییر نمی‌دهد.
- برای اولین خروجی، اجرای بدون `--query` و بدون بازه تاریخ پیشنهاد می‌شود تا خط مبنا قابل مقایسه باشد.
- گزارش شامل SQL و پارامترهاست؛ آن را عمومی منتشر نکنید چون ممکن است شناسه‌ها یا عبارت جست‌وجو در آن باشد.
