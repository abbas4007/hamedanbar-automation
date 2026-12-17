# HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1: add the returned-for-correction member notification kind.
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0013_migrate_legacy_education"),
    ]

    operations = [
        migrations.AlterField(
            model_name="membernotification",
            name="kind",
            field=models.CharField(
                choices=[
                    ("delivery_received", "ابلاغ جدید"),
                    ("request_in_review", "شروع بررسی درخواست"),
                    ("request_registered", "ثبت درخواست در دبیرخانه"),
                    ("request_rejected", "رد درخواست"),
                    ("request_returned", "عودت برای رفع نقص"),
                ],
                db_index=True,
                max_length=32,
            ),
        ),
    ]
