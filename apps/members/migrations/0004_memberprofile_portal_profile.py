from django.db import migrations, models
import apps.members.private_storage


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0003_memberprofile_case_number"),
    ]

    operations = [
        migrations.AddField(
            model_name="memberprofile",
            name="office_phone",
            field=models.CharField(blank=True, max_length=25, verbose_name="تلفن دفتر"),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="office_address",
            field=models.TextField(blank=True, verbose_name="نشانی دفتر"),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="postal_code",
            field=models.CharField(blank=True, max_length=10, verbose_name="کد پستی دفتر"),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="education_level",
            field=models.CharField(blank=True, choices=[("associate", "کاردانی"), ("bachelor", "کارشناسی"), ("master", "کارشناسی ارشد"), ("doctorate", "دکتری"), ("other", "سایر")], max_length=20, verbose_name="مقطع تحصیلی"),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="education_field",
            field=models.CharField(blank=True, max_length=120, verbose_name="رشته تحصیلی"),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="university_name",
            field=models.CharField(blank=True, max_length=160, verbose_name="دانشگاه"),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="graduation_year",
            field=models.PositiveSmallIntegerField(blank=True, null=True, verbose_name="سال فراغت از تحصیل"),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="practice_areas",
            field=models.TextField(blank=True, verbose_name="حوزه‌های فعالیت"),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="profile_photo",
            field=models.FileField(blank=True, storage=apps.members.private_storage.PrivateMemberProfileStorage(), upload_to=apps.members.private_storage.member_profile_photo_upload_to, verbose_name="تصویر پروفایل"),
        ),
    ]
