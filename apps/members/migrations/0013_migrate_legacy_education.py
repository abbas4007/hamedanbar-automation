
from django.db import migrations


def migrate_legacy_education(apps, schema_editor):
    MemberProfile = apps.get_model("members", "MemberProfile")
    MemberEducation = apps.get_model("members", "MemberEducation")

    db_alias = schema_editor.connection.alias

    valid_levels = {
        "diploma",
        "associate",
        "bachelor",
        "master",
        "doctorate",
        "other",
    }

    profiles = MemberProfile.objects.using(db_alias).all()

    for profile in profiles.iterator():
        old_level = (profile.education_level or "").strip()
        old_field = (profile.education_field or "").strip()
        old_university = (profile.university_name or "").strip()
        old_year = profile.graduation_year

        # اگر هیچ اطلاعات تحصیلی ثبت نشده، رکورد نساز.
        if not any((old_level, old_field, old_university, old_year)):
            continue

        notes = ""

        # مقدارهای غیرمنتظره را هم از بین نبر.
        if old_level and old_level not in valid_levels:
            notes = f"مقطع ثبت‌شده در مدل قبلی: {old_level}"

        MemberEducation.objects.using(db_alias).create(
            member_profile_id=profile.pk,
            degree_level=old_level if old_level in valid_levels else "",
            field_of_study=old_field,
            university_name=old_university,
            graduation_year=old_year,
            notes=notes,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0012_alter_membereducation_degree_level"),
    ]

    operations = [
        migrations.RunPython(
            migrate_legacy_education,
            migrations.RunPython.noop,
        ),
    ]
