from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("secretariat", "0030_targeted_inbox_and_event_indexes"),
    ]

    operations = [
        migrations.RemoveIndex(
            model_name="delivery",
            name="sec_del_user_sort_idx",
        ),
        migrations.RemoveIndex(
            model_name="deliveryevent",
            name="sec_event_del_time_idx",
        ),
        migrations.RemoveIndex(
            model_name="onlinerequestevent",
            name="onreq_event_latest_idx",
        ),
        migrations.AddIndex(
            model_name="onlinerequestevent",
            index=models.Index(
                fields=["online_request", "event_type"],
                name="onreq_evt_req_type_idx",
            ),
        ),
    ]
