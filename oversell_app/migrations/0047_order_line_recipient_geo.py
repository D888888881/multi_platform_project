from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0046_map_tracking_outbound_qty"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderline",
            name="recipient_state",
            field=models.CharField(blank=True, db_index=True, default="", max_length=128),
        ),
        migrations.AddField(
            model_name="orderline",
            name="recipient_city",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
    ]
