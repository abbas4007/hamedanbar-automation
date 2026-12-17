# Generated for official letterhead snapshots and final archive audit metadata.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import apps.secretariat.models
import apps.secretariat.private_storage


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0033_merge_online_request_and_outgoing_letter_metadata"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="deliveryevent",
            name="event_type",
            field=models.CharField(
                choices=[
                    ("created", "ایجاد ارجاع"), ("registered", "ثبت در دبیرخانه"),
                    ("received", "دریافت"), ("viewed", "مشاهده"),
                    ("attachment_downloaded", "دانلود پیوست"), ("assigned", "تخصیص به کارمند"),
                    ("forwarded", "ارجاع مجدد"), ("in_progress", "شروع رسیدگی"),
                    ("completed", "اتمام اقدام"), ("archived", "بایگانی نهایی نامه"),
                    ("reopened", "بازگشایی از بایگانی"), ("returned", "عودت"),
                    ("canceled", "لغو"), ("note_added", "ثبت توضیح"),
                    ("content_updated", "ویرایش متن نامه"),
                ], db_index=True, max_length=30, verbose_name="نوع رویداد",
            ),
        ),
        migrations.CreateModel(
            name="AssociationLetterheadSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("president_name", models.CharField(max_length=250, verbose_name="نام رئیس کانون")),
                ("president_title", models.CharField(default="رئیس کانون وکلای دادگستری استان همدان", max_length=250, verbose_name="عنوان سمت رئیس")),
                ("signature_image", models.FileField(blank=True, max_length=500, storage=apps.secretariat.private_storage.PrivateOnlineRequestStorage(), upload_to=apps.secretariat.models.letterhead_asset_upload_to, verbose_name="تصویر امضای رسمی رئیس")),
                ("seal_image", models.FileField(blank=True, max_length=500, storage=apps.secretariat.private_storage.PrivateOnlineRequestStorage(), upload_to=apps.secretariat.models.letterhead_asset_upload_to, verbose_name="تصویر مهر کانون")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="آخرین ویرایش")),
                ("association", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="letterhead_settings", to="organizations.association", verbose_name="کانون")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="updated_letterhead_settings", to=settings.AUTH_USER_MODEL, verbose_name="آخرین ویرایش‌کننده")),
            ],
            options={"verbose_name": "تنظیمات سربرگ و امضای رسمی", "verbose_name_plural": "تنظیمات سربرگ و امضای رسمی"},
        ),
        migrations.AddField(
            model_name="letter",
            name="president_signature_snapshot",
            field=models.FileField(blank=True, max_length=500, storage=apps.secretariat.private_storage.PrivateOnlineRequestStorage(), upload_to=apps.secretariat.models.letter_signature_snapshot_upload_to, verbose_name="نسخه تاریخی امضای رئیس"),
        ),
        migrations.AddField(
            model_name="letter",
            name="president_seal_snapshot",
            field=models.FileField(blank=True, max_length=500, storage=apps.secretariat.private_storage.PrivateOnlineRequestStorage(), upload_to=apps.secretariat.models.letter_signature_snapshot_upload_to, verbose_name="نسخه تاریخی مهر کانون"),
        ),
        migrations.AddField(
            model_name="letter",
            name="archived_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="زمان بایگانی نهایی"),
        ),
        migrations.AddField(
            model_name="letter",
            name="archived_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="archived_secretariat_letters", to=settings.AUTH_USER_MODEL, verbose_name="بایگانی‌کننده"),
        ),
    ]
