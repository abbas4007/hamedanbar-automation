# دامنه و وضعیت بررسی — بستهٔ Rebased

- Snapshot مبنا: دقیقاً فایل‌های موجود در `hmb_patch_review_sources.zip` ارسالی کاربر در همین گفت‌وگو.
- ۲۲ فایل موجود با SHA-256 بررسی می‌شوند؛ هیچ فایل متنی موجودی بدون تطبیق هش جایگزین نمی‌شود.
- فایل‌های جدید: دو مجموعه تست و دو migration افزایشی.
- نصب‌کننده fail-closed و idempotent است و قبل از نوشتن، همهٔ فایل‌های موجود و جدید را preflight می‌کند.
- موارد استقرار عمداً خارج از دامنه‌اند.
- تست‌های واقعی Django/PostgreSQL در محیط ساخت اجرا نشده‌اند و باید روی پروژهٔ محلی اجرا شوند.


V3 test-isolation correction: the disabled-VAPID endpoint test now uses Django override_settings with empty WEBPUSH_VAPID_PUBLIC_KEY, WEBPUSH_VAPID_PRIVATE_KEY_PATH and WEBPUSH_VAPID_SUBJECT. It no longer depends on or requires deleting the developer machine's actual Windows user-level VAPID environment variables.
