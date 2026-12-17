import django.db.models.deletion
from django.db import migrations, models


def make_president_member_only(apps, schema_editor):
    OrganizationalPosition = apps.get_model("organizations", "OrganizationalPosition")
    db = schema_editor.connection.alias
    OrganizationalPosition.objects.using(db).filter(code="president").update(
        allow_members=True,
        allow_staff=False,
    )


def reverse_noop(apps, schema_editor):
    # Keep corrected member-only data on rollback; never re-enable employee assignment.
    pass


class Migration(migrations.Migration):
    dependencies = [("organizations", "0011_organizationalposition_internal_code")]

    operations = [
        migrations.AlterField(
            model_name="associationleadershipassignment",
            name="membership",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="leadership_assignments",
                to="organizations.staffmembership",
                verbose_name="کارمند کانون",
            ),
        ),
        migrations.RunPython(make_president_member_only, reverse_noop),
    ]
