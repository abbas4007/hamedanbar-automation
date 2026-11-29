# Generated for removal of the unused action-deadline feature.
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("secretariat", "0009_alter_deliveryevent_event_type"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="delivery",
            name="due_at",
        ),
    ]
