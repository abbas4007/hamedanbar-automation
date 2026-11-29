from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0011_onlinerequest_correction_status"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SecretariatNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("request_submitted", "درخواست آنلاین جدید"), ("correction_submitted", "ارسال پاسخ رفع نقص")], db_index=True, max_length=32, verbose_name="نوع اعلان")),
                ("title", models.CharField(max_length=180, verbose_name="عنوان")),
                ("message", models.CharField(blank=True, max_length=500, verbose_name="پیام")),
                ("dedupe_key", models.CharField(editable=False, max_length=150, unique=True)),
                ("created_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("read_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("event", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="secretariat_notifications", to="secretariat.onlinerequestevent", verbose_name="رویداد مبدأ")),
                ("online_request", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="secretariat_notifications", to="secretariat.onlinerequest", verbose_name="درخواست مرتبط")),
                ("recipient", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="secretariat_notifications", to=settings.AUTH_USER_MODEL, verbose_name="دریافت‌کننده")),
            ],
            options={
                "verbose_name": "اعلان دبیرخانه",
                "verbose_name_plural": "اعلان‌های دبیرخانه",
                "ordering": ("-created_at", "-pk"),
            },
        ),
        migrations.AddConstraint(
            model_name="secretariatnotification",
            constraint=models.UniqueConstraint(fields=("recipient", "event"), name="sec_notif_rec_evt_uniq"),
        ),
        migrations.AddIndex(
            model_name="secretariatnotification",
            index=models.Index(fields=["recipient", "read_at", "-created_at"], name="sec_notif_inbox_idx"),
        ),
    ]
