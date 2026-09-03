from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0042_stock_snapshot_warehouse_avail"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="age_batch_lines",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
