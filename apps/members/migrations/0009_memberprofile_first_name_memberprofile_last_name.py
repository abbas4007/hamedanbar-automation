
from django.db import migrations, models


def copy_member_identity_to_profile(apps, schema_editor):
    """
    Copy member names from User to MemberProfile.

    Existing non-empty profile values are never overwritten.
    User identity fields remain untouched.
    """
    MemberProfile = apps.get_model("members", "MemberProfile")
    db_alias = schema_editor.connection.alias

    last_pk = None

    base_queryset = (
        MemberProfile.objects.using(db_alias)
        .select_related("user")
        .order_by("pk")
    )

    while True:
        queryset = base_queryset

        if last_pk is not None:
            queryset = queryset.filter(pk__gt=last_pk)

        batch = list(queryset[:500])

        if not batch:
            break

        for profile in batch:
            user = profile.user
            changes = {}

            source_first_name = user.first_name or ""
            source_last_name = user.last_name or ""

            if (
                not (profile.first_name or "").strip()
                and source_first_name.strip()
            ):
                changes["first_name"] = source_first_name

            if (
                not (profile.last_name or "").strip()
                and source_last_name.strip()
            ):
                changes["last_name"] = source_last_name

            if changes:
                MemberProfile.objects.using(db_alias).filter(
                    pk=profile.pk
                ).update(**changes)

        last_pk = batch[-1].pk


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0008_alter_memberprofile_license_number"),
    ]

    operations = [
        migrations.AddField(
            model_name="memberprofile",
            name="first_name",
            field=models.CharField(
                blank=True,
                default="",
                max_length=150,
                verbose_name="نام",
            ),
        ),
        migrations.AddField(
            model_name="memberprofile",
            name="last_name",
            field=models.CharField(
                blank=True,
                default="",
                max_length=150,
                verbose_name="نام خانوادگی",
            ),
        ),
        migrations.RunPython(
            copy_member_identity_to_profile,
            migrations.RunPython.noop,
        ),
    ]
