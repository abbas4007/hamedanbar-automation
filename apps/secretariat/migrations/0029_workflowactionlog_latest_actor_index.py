from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("secretariat", "0028_onlinerequestreturnedsmsoutbox"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="workflowactionlog",
            index=models.Index(
                fields=["workflow_run", "to_stage", "-occurred_at", "-id"],
                name="sec_wf_prev_actor_idx",
            ),
        ),
    ]
