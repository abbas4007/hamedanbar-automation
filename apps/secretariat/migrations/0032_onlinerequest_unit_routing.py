from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("organizations", "0009_organizationalunit_is_routable_and_more"),
        ("secretariat", "0031_refine_targeted_indexes"),
    ]

    operations = [
        migrations.AddField(
            model_name="onlinerequest",
            name="current_unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="routed_online_requests",
                to="organizations.organizationalunit",
                verbose_name="واحد در حال رسیدگی",
            ),
        ),
        migrations.AddField(
            model_name="onlinerequest",
            name="current_unit_assigned_at",
            field=models.DateTimeField(
                blank=True,
                null=True,
                verbose_name="زمان ارجاع به واحد",
            ),
        ),
        migrations.AddIndex(
            model_name="onlinerequest",
            index=models.Index(
                fields=["current_unit", "status", "-submitted_at"],
                name="onreq_unit_status_idx",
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
                    ("assignment_pending", "در انتظار تعیین مسئول پذیرش"),
                    ("assigned", "تخصیص به مسئول پذیرش"),
                    ("reassigned", "تغییر مسئول پذیرش"),
                    ("routed", "ارجاع به واحد سازمانی"),
                ],
                db_index=True,
                max_length=32,
            ),
        ),
        migrations.AlterField(
            model_name="secretariatnotification",
            name="kind",
            field=models.CharField(
                choices=[
                    ("request_submitted", "درخواست آنلاین جدید"),
                    ("correction_submitted", "ارسال پاسخ رفع نقص"),
                    ("routed_to_unit", "ارجاع درخواست به واحد"),
                ],
                db_index=True,
                max_length=32,
                verbose_name="نوع اعلان",
            ),
        ),
        migrations.AddConstraint(
            model_name="onlinerequest",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(
                        current_unit__isnull=True,
                        current_unit_assigned_at__isnull=True,
                    )
                    | models.Q(
                        current_unit__isnull=False,
                        current_unit_assigned_at__isnull=False,
                        assigned_to__isnull=True,
                        assigned_at__isnull=True,
                    )
                ),
                name="onreq_unit_assignment_pair_chk",
            ),
        ),
    ]
