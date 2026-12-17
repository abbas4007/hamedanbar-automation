# HMB_NOTIFICATION_PWA_V1
# Generated for the staff workflow notification and Web Push layer.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0026_onlinerequestrejectionsmsoutbox"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="StaffDeliveryNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(db_index=True, max_length=32, verbose_name="نوع رویداد")),
                ("title", models.CharField(max_length=180, verbose_name="عنوان")),
                ("message", models.CharField(blank=True, max_length=500, verbose_name="پیام")),
                ("dedupe_key", models.CharField(editable=False, max_length=180, unique=True)),
                ("created_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("read_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("delivery", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="staff_notifications", to="secretariat.delivery", verbose_name="ارجاع مرتبط")),
                ("event", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="staff_notifications", to="secretariat.deliveryevent", verbose_name="رویداد مبدأ")),
                ("recipient", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="staff_delivery_notifications", to=settings.AUTH_USER_MODEL, verbose_name="دریافت‌کننده")),
            ],
            options={
                "verbose_name": "اعلان گردش نامه کارکنان",
                "verbose_name_plural": "اعلان‌های گردش نامه کارکنان",
                "ordering": ("-created_at", "-pk"),
            },
        ),
        migrations.AddIndex(
            model_name="staffdeliverynotification",
            index=models.Index(fields=["recipient", "read_at", "-created_at"], name="staff_dnot_inbox_idx"),
        ),
        migrations.CreateModel(
            name="WebPushSubscription",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("endpoint", models.CharField(max_length=2048, unique=True, verbose_name="نشانی اشتراک Push")),
                ("p256dh", models.CharField(max_length=255, verbose_name="کلید عمومی دستگاه")),
                ("auth", models.CharField(max_length=255, verbose_name="کلید احراز هویت دستگاه")),
                ("user_agent", models.CharField(blank=True, default="", max_length=512)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("last_seen_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="webpush_subscriptions", to=settings.AUTH_USER_MODEL, verbose_name="کاربر")),
            ],
            options={"verbose_name": "دستگاه اعلان Push", "verbose_name_plural": "دستگاه‌های اعلان Push"},
        ),
        migrations.AddIndex(
            model_name="webpushsubscription",
            index=models.Index(fields=["user", "is_active"], name="webpush_user_active_idx"),
        ),
        migrations.CreateModel(
            name="WebPushOutbox",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_key", models.CharField(editable=False, max_length=180, unique=True)),
                ("title", models.CharField(max_length=180)),
                ("body", models.CharField(blank=True, max_length=300)),
                ("target_url", models.CharField(default="/", max_length=500)),
                ("status", models.CharField(choices=[("pending", "در انتظار ارسال"), ("sending", "در حال ارسال"), ("sent", "ارسال‌شده"), ("failed", "ارسال ناموفق"), ("no_subscriptions", "بدون دستگاه فعال")], db_index=True, default="pending", max_length=20)),
                ("attempt_count", models.PositiveSmallIntegerField(default=0)),
                ("last_error", models.CharField(blank=True, default="", max_length=300)),
                ("last_enqueued_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("recipient", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="webpush_outbox_items", to=settings.AUTH_USER_MODEL, verbose_name="دریافت‌کننده")),
            ],
            options={"verbose_name": "صف ارسال اعلان Push", "verbose_name_plural": "صف ارسال اعلان‌های Push", "ordering": ("created_at", "pk")},
        ),
        migrations.AddIndex(
            model_name="webpushoutbox",
            index=models.Index(fields=["status", "created_at"], name="webpush_status_created_idx"),
        ),
        migrations.AddIndex(
            model_name="webpushoutbox",
            index=models.Index(fields=["status", "last_enqueued_at"], name="webpush_status_queue_idx"),
        ),
    ]
