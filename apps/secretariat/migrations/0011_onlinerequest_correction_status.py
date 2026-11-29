# Copy to apps/secretariat/migrations/0011_onlinerequest_correction_status.py
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0010_remove_delivery_due_at"),
    ]

    operations = [
        migrations.AlterField(
            model_name="onlinerequest",
            name="status",
            field=models.CharField(
                choices=[
                    ("submitted", "ارسال‌شده"),
                    ("in_review", "در حال بررسی"),
                    ("registered", "ثبت‌شده در دبیرخانه"),
                    ("rejected", "ردشده"),
                    ("returned", "عودت برای رفع نقص"),
                ],
                db_index=True,
                default="submitted",
                max_length=12,
                verbose_name="وضعیت",
            ),
        ),
        migrations.AlterField(
            model_name="onlinerequestevent",
            name="event_type",
            field=models.CharField(
                choices=[
                    ("submitted", "ارسال درخواست"),
                    ("review_started", "شروع بررسی"),
                    ("registered", "ثبت در دبیرخانه"),
                    ("rejected", "رد درخواست"),
                    ("returned", "عودت برای رفع نقص"),
                    ("correction_submitted", "ارسال پاسخ رفع نقص"),
                    ("attachment_downloaded", "دانلود پیوست"),
                ],
                db_index=True,
                max_length=32,
            ),
        ),
    ]
