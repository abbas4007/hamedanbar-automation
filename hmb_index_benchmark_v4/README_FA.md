# بنچمارک V4 — مقایسه شکل‌های واقعی فیلتر کارتابل مکاتبات

این بسته فقط فرمان موقت `benchmark_secretariat_indexes` را ارتقا می‌دهد و سه شکل را کنار هم می‌سنجد:

1. `OR + DISTINCT` فعلی
2. `OR` بدون DISTINCT (با توجه به constraint دیتابیس که دقیقاً یکی از recipient_unit/recipient_user را مجاز می‌کند)
3. `pk__in` روی `UNION ALL` دو شاخه، سپس فیلتر وضعیت/ارجاع/مرتب‌سازی در Query بیرونی

همچنین همان Query مبتنی بر `UNION ALL` مستقیم V3 حفظ شده است. اجرا روی PostgreSQL TEMP tables و داده مصنوعی تصادفی است؛ داده‌ها، Migrationها و Indexهای دائمی تغییر نمی‌کنند.

## نصب و اجرا

از ریشه پروژه، ZIP را استخراج کنید و اجرا کنید:

```powershell
python .\hmb_index_benchmark_v4\install_index_benchmark_v4.py
python manage.py benchmark_secretariat_indexes --rows 100000 --repeats 7
```

نصاب فقط در صورت تطبیق SHA256 نسخه V3 فرمان بنچمارک نصب می‌کند؛ در صورت تفاوت نسخه، متوقف می‌شود.
