"""Backfill canonical registry-number keys and enforce semantic uniqueness."""
from __future__ import annotations

import unicodedata

from django.db import migrations, models


def _normalize(value):
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).strip()
    text = "".join(
        char
        for char in text
        if unicodedata.category(char) not in {"Cf", "Cc", "Cs"}
    )
    digits = {
        **{chr(ord("۰") + index): str(index) for index in range(10)},
        **{chr(ord("٠") + index): str(index) for index in range(10)},
    }
    replacements = {
        "ي": "ی",
        "ى": "ی",
        "ك": "ک",
        "ـ": "",
        "／": "/",
        "⁄": "/",
        "∕": "/",
        "－": "-",
        "–": "-",
        "—": "-",
    }
    text = text.translate(str.maketrans({**digits, **replacements}))
    return "".join(char for char in text if not char.isspace()).upper()


def populate_registration_number_keys(apps, schema_editor):
    Letter = apps.get_model("secretariat", "Letter")
    database = schema_editor.connection.alias
    rows = list(
        Letter.objects.using(database)
        .exclude(registration_number="")
        .only("pk", "association_id", "registration_number")
        .order_by("pk")
    )

    groups = {}
    changes = []
    invalid = []
    for row in rows:
        key = _normalize(row.registration_number)
        if not key or len(key) > 50:
            invalid.append((row.pk, row.registration_number))
            continue
        group_key = (row.association_id, key)
        groups.setdefault(group_key, []).append((row.pk, row.registration_number))
        row.registration_number_normalized = key
        changes.append(row)

    collisions = [
        (group_key, values)
        for group_key, values in groups.items()
        if len(values) > 1
    ]
    if invalid or collisions:
        details = []
        if collisions:
            details.append(
                "شماره‌های ثبت معادل در یک کانون پیدا شدند: "
                + "; ".join(
                    f"association={group_key[0]}, canonical={group_key[1]!r}, records={values!r}"
                    for group_key, values in collisions[:10]
                )
            )
        if invalid:
            details.append(
                "شماره ثبت خالی/نامعتبر یا بیش از ۵۰ نویسه پس از استانداردسازی: "
                + repr(invalid[:10])
            )
        raise RuntimeError(
            "مهاجرت کلید استاندارد شماره ثبت متوقف شد تا تعارض‌ها دستی بررسی شوند. "
            + " | ".join(details)
        )

    if changes:
        Letter.objects.using(database).bulk_update(
            changes,
            fields=("registration_number_normalized",),
            batch_size=500,
        )


def noop_reverse(apps, schema_editor):
    # Original display strings remain untouched; the derived key can be cleared.
    Letter = apps.get_model("secretariat", "Letter")
    Letter.objects.using(schema_editor.connection.alias).update(
        registration_number_normalized=""
    )


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0005_onlinerequest_onlinerequestattachment_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="letter",
            name="registration_number_normalized",
            field=models.CharField(
                blank=True,
                default="",
                editable=False,
                max_length=50,
                verbose_name="کلید استاندارد شماره ثبت",
            ),
        ),
        migrations.RunPython(
            populate_registration_number_keys,
            reverse_code=noop_reverse,
        ),
        migrations.AddConstraint(
            model_name="letter",
            constraint=models.UniqueConstraint(
                condition=models.Q(("registration_number_normalized", ""), _negated=True),
                fields=("association", "registration_number_normalized"),
                name="sec_letter_reg_norm_unique",
            ),
        ),
    ]
