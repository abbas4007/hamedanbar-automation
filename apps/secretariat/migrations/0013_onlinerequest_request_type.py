from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0012_secretariatnotification"),
    ]

    operations = [
        migrations.AddField(
            model_name="onlinerequest",
            name="request_type",
            field=models.CharField(
                choices=[
                    ("internship_license", "امور پروانه کارآموزی"),
                    ("supervisor", "تعیین یا تغییر سرپرست کارآموز"),
                    ("license_renewal", "تمدید پروانه وکالت"),
                    ("exam", "آزمون و امور امتحانی"),
                    ("transfer", "انتقال"),
                    ("suspension", "تعلیق یا رفع تعلیق"),
                    ("legal_aid", "امور معاضدت قضایی"),
                    ("complaint", "شکایت و درخواست رسیدگی"),
                    ("election", "امور انتخابات کانون"),
                    ("certificate", "صدور گواهی و تأییدیه"),
                    ("other", "سایر درخواست‌ها"),
                ],
                db_index=True,
                default="other",
                max_length=32,
                verbose_name="نوع درخواست",
            ),
        ),
    ]
