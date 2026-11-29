# Synchronize DeliveryEvent choices with the current models.py state.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("secretariat", "0008_private_attachment_storage"),
    ]

    operations = [
        migrations.AlterField(
            model_name="deliveryevent",
            name="event_type",
            field=models.CharField(
                choices=[
                    ("created", "ایجاد ارجاع"),
                    ("registered", "ثبت در دبیرخانه"),
                    ("received", "دریافت"),
                    ("viewed", "مشاهده"),
                    ("attachment_downloaded", "دانلود پیوست"),
                    ("assigned", "تخصیص به کارمند"),
                    ("forwarded", "ارجاع مجدد"),
                    ("in_progress", "شروع رسیدگی"),
                    ("completed", "مختومه‌شدن"),
                    ("returned", "عودت"),
                    ("canceled", "لغو"),
                    ("note_added", "ثبت توضیح"),
                    ("content_updated", "ویرایش متن نامه"),
                ],
                db_index=True,
                max_length=30,
                verbose_name="نوع رویداد",
            ),
        ),
    ]
