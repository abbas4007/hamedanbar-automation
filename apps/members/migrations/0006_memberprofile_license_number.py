# Additive first phase of unifying membership_number and case_number.
# The old fields are intentionally retained until all application references
# have been migrated and existing duplicate identifiers have been resolved.
from django.db import migrations, models


_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def _normalize_identifier(value):
    if value is None:
        return None
    normalized = "".join(str(value).translate(_DIGIT_TRANSLATION).split())
    return normalized or None


def copy_legacy_identifiers(apps, schema_editor):
    MemberProfile = apps.get_model("members", "MemberProfile")
    database = schema_editor.connection.alias
    pending = []
    conflicts = []

    queryset = MemberProfile.objects.using(database).all().only(
        "pk", "membership_number", "case_number", "license_number"
    )

    for profile in queryset.iterator(chunk_size=500):
        membership_number = _normalize_identifier(profile.membership_number)
        case_number = _normalize_identifier(profile.case_number)

        if membership_number and case_number and membership_number != case_number:
            conflicts.append(profile.pk)
            continue

        # If both legacy columns are populated with the same value, copy once.
        # If only one is populated, preserve that value as the unified identifier.
        value = membership_number or case_number
        if value:
            profile.license_number = value
            pending.append(profile)

    if conflicts:
        sample = ", ".join(str(pk) for pk in conflicts[:20])
        raise RuntimeError(
            "Cannot unify member identifiers: both legacy fields contain "
            "different values for MemberProfile IDs: " + sample
        )

    # Do not enforce uniqueness in this phase. Existing cross-field collisions
    # (including deliberate test data) must be reviewed before the unique
    # constraint is introduced in a later migration.
    for start in range(0, len(pending), 500):
        MemberProfile.objects.using(database).bulk_update(
            pending[start : start + 500],
            ["license_number"],
            batch_size=500,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0005_profile_photo_edit_window"),
    ]

    operations = [
        migrations.AddField(
            model_name="memberprofile",
            name="license_number",
            field=models.CharField(
                blank=True,
                db_index=True,
                max_length=64,
                null=True,
                verbose_name="شماره پرونده/پروانه",
                help_text=(
                    "شناسه رسمی عضو در کانون؛ شماره کارآموزی و پروانه وکالت "
                    "یک شناسه هستند."
                ),
            ),
        ),
        migrations.RunPython(
            copy_legacy_identifiers,
            migrations.RunPython.noop,
        ),
    ]
