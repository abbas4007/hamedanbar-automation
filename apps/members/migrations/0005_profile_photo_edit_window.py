# Generated for the lawyer profile-photo editing windows.
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0004_memberprofile_portal_profile"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ProfilePhotoEditWindow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(help_text="مثلاً: نوبت به‌روزرسانی تصویر پروفایل آذرماه", max_length=120, verbose_name="عنوان بازه")),
                ("starts_at", models.DateTimeField(verbose_name="شروع بازه")),
                ("ends_at", models.DateTimeField(verbose_name="پایان بازه")),
                ("is_active", models.BooleanField(default=True, verbose_name="فعال")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="زمان ایجاد")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="آخرین ویرایش")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="profile_photo_edit_windows", to=settings.AUTH_USER_MODEL, verbose_name="ایجادکننده")),
            ],
            options={
                "verbose_name": "بازه مجاز ویرایش عکس وکیل",
                "verbose_name_plural": "بازه‌های مجاز ویرایش عکس وکلا",
                "ordering": ("-starts_at", "-pk"),
            },
        ),
        migrations.AddConstraint(
            model_name="profilephotoeditwindow",
            constraint=models.CheckConstraint(condition=models.Q(("ends_at__gt", models.F("starts_at"))), name="mem_photo_window_range_ck"),
        ),
    ]
