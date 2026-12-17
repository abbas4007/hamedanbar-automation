# HMB_LAWYER_NOTIFICATIONS_RETURN_SMS_V1: durable SMS outbox for each returned-for-correction event.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0027_notification_pwa"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OnlineRequestReturnedSMSOutbox",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("destination_mobile", models.CharField(blank=True, default="", max_length=20, verbose_name="شماره مقصد")),
                ("tracking_code", models.CharField(max_length=32, verbose_name="کد پیگیری")),
                ("member_type", models.CharField(max_length=16, verbose_name="نوع عضو")),
                ("status", models.CharField(choices=[("pending", "در انتظار ارسال"), ("sending", "در حال ارسال"), ("sent", "ارسال تأییدشده"), ("failed", "ارسال ناموفق"), ("unknown", "نتیجه ارسال نامشخص")], db_index=True, default="pending", max_length=12, verbose_name="وضعیت ارسال")),
                ("attempt_count", models.PositiveSmallIntegerField(default=0, verbose_name="تعداد تلاش ارسال")),
                ("provider_message_id", models.CharField(blank=True, default="", max_length=100, verbose_name="شناسه پیامک قاصدک")),
                ("last_error", models.CharField(blank=True, default="", max_length=500, verbose_name="آخرین خطا")),
                ("started_at", models.DateTimeField(blank=True, null=True, verbose_name="زمان شروع ارسال")),
                ("sent_at", models.DateTimeField(blank=True, null=True, verbose_name="زمان تأیید ارسال")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="زمان ایجاد")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="آخرین تغییر")),
                ("last_enqueued_at", models.DateTimeField(blank=True, null=True, verbose_name="آخرین زمان ورود به صف")),
                ("last_retried_at", models.DateTimeField(blank=True, null=True, verbose_name="آخرین زمان تلاش مجدد")),
                ("last_retried_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="retried_online_request_returned_sms", to=settings.AUTH_USER_MODEL, verbose_name="عامل آخرین تلاش مجدد")),
                ("online_request", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="returned_sms_outboxes", to="secretariat.onlinerequest", verbose_name="درخواست آنلاین")),
                ("return_event", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="returned_sms_outbox", to="secretariat.onlinerequestevent", verbose_name="رویداد عودت")),
            ],
            options={
                "verbose_name": "پیامک عودت درخواست آنلاین",
                "verbose_name_plural": "پیامک‌های عودت درخواست آنلاین",
                "ordering": ("-created_at", "-pk"),
            },
        ),
        migrations.AddIndex(
            model_name="onlinerequestreturnedsmsoutbox",
            index=models.Index(fields=["status", "created_at"], name="onreq_ret_sms_status_idx"),
        ),
        migrations.AddIndex(
            model_name="onlinerequestreturnedsmsoutbox",
            index=models.Index(fields=["status", "last_enqueued_at"], name="onreq_ret_sms_queue_idx"),
        ),
        migrations.AddIndex(
            model_name="onlinerequestreturnedsmsoutbox",
            index=models.Index(fields=["online_request", "created_at"], name="onreq_ret_sms_req_idx"),
        ),
    ]
