# Add manager-scoped delegation and an auditable return path for delegated work.
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0034_official_letterhead_and_archive"),
        ("organizations", "0009_organizationalunit_is_routable_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="workflowstage",
            name="delegation_unit",
            field=models.ForeignKey(
                blank=True,
                help_text="در صورت تعیین، واگذاری مدیریتی فقط به این واحد محدود می‌شود؛ در غیر این صورت مقصد هنگام اقدام انتخاب می‌شود.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="secretariat_workflow_delegation_stages",
                to="organizations.organizationalunit",
                verbose_name="واحد مجاز برای واگذاری از سمت مدیریتی",
            ),
        ),
        migrations.AlterField(
            model_name="workflowactionlog",
            name="action",
            field=models.CharField(
                choices=[
                    ("approve", "تأیید"),
                    ("reject", "رد"),
                    ("refer", "ارجاع به مرحله بعد"),
                    ("return", "بازگشت به مرحله قبل"),
                    ("request_changes", "درخواست اصلاح"),
                    ("comment", "ثبت نظر بدون تغییر مرحله"),
                    ("delegate", "واگذاری به کارمند دیگر"),
                    ("complete_delegation", "ارسال گزارش به مقام ارجاع‌دهنده"),
                    ("hold", "توقف / انتظار پاسخ"),
                    ("resume", "ادامه گردش کار"),
                ],
                max_length=24,
                verbose_name="اقدام",
            ),
        ),
    ]
