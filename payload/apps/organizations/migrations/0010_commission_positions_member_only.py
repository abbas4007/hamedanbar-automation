from django.db import migrations


def restrict_commission_positions(apps, schema_editor):
    OrganizationalPosition = apps.get_model("organizations", "OrganizationalPosition")
    alias = schema_editor.connection.alias
    OrganizationalPosition.objects.using(alias).filter(
        code__in=("commission_head", "commission_member"),
        allow_members=True,
        allow_staff=True,
    ).update(allow_staff=False)



class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0009_organizationalunit_is_routable_and_more"),
    ]

    operations = [
        migrations.RunPython(
            restrict_commission_positions,
            migrations.RunPython.noop,
        ),
    ]
