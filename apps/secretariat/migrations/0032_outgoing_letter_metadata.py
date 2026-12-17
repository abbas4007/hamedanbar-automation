from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("secretariat", "0031_refine_targeted_indexes"),
    ]

    operations = [
        migrations.AddField(
            model_name="letter",
            name="recipient_title",
            field=models.CharField(blank=True, max_length=250, verbose_name="عنوان / خطاب گیرنده"),
        ),
        migrations.AddField(
            model_name="letter",
            name="issue_date",
            field=models.DateField(blank=True, null=True, verbose_name="تاریخ صدور نامه"),
        ),
        migrations.AddField(
            model_name="letter",
            name="beneficiary_name",
            field=models.CharField(blank=True, max_length=250, verbose_name="ذی‌نفع / وکیل مرتبط"),
        ),
        migrations.AddField(
            model_name="letter",
            name="beneficiary_license_number",
            field=models.CharField(blank=True, max_length=64, verbose_name="شماره پروانه / پرونده ذی‌نفع"),
        ),
        migrations.AddField(
            model_name="letter",
            name="signatory_name",
            field=models.CharField(blank=True, max_length=250, verbose_name="نام امضاکننده مجاز"),
        ),
        migrations.AddField(
            model_name="letter",
            name="signatory_title",
            field=models.CharField(blank=True, max_length=250, verbose_name="سمت امضاکننده"),
        ),
        migrations.AddField(
            model_name="letter",
            name="registry_note",
            field=models.TextField(blank=True, verbose_name="یادداشت داخلی دبیرخانه"),
        ),
    ]
