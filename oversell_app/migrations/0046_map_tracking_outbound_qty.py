from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0045_stock_snapshot_pending_replenish"),
    ]

    operations = [
        migrations.AddField(
            model_name="maptracking",
            name="outbound_qty",
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
