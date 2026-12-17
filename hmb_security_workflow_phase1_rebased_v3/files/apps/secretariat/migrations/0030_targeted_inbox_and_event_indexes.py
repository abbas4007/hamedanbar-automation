from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("secretariat", "0029_workflowactionlog_latest_actor_index"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="delivery",
            index=models.Index(
                fields=["recipient_unit", "-sent_at", "-id"],
                name="sec_del_unit_sort_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="delivery",
            index=models.Index(
                fields=["recipient_user", "-sent_at", "-id"],
                name="sec_del_user_sort_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="deliveryevent",
            index=models.Index(
                fields=["delivery", "occurred_at", "id"],
                name="sec_event_del_time_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="onlinerequest",
            index=models.Index(
                fields=["association", "-submitted_at", "-id"],
                name="onreq_assoc_recent_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="onlinerequest",
            index=models.Index(
                fields=["assigned_to", "association", "-submitted_at", "-id"],
                name="onreq_assign_recent_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="onlinerequestevent",
            index=models.Index(
                fields=["online_request", "event_type", "-occurred_at", "-id"],
                name="onreq_event_latest_idx",
            ),
        ),
    ]
