# Generated manually for the separate member case-file identifier.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0002_membernotification"),
    ]

    operations = [
        migrations.AddField(
            model_name="memberprofile",
            name="case_number",
            field=models.CharField(
                blank=True,
                max_length=30,
                null=True,
                unique=True,
                verbose_name="شماره پرونده",
                help_text="شناسه پرونده داخلی عضو در کانون؛ مستقل از شماره عضویت یا پروانه.",
            ),
        ),
    ]
