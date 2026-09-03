# Generated manually for stock age fields on StockSnapshot

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0039_operator_performance_target"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="stock_age_days",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="age_qty_0_30",
            field=models.IntegerField(default=0),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="age_qty_31_60",
            field=models.IntegerField(default=0),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="age_qty_61_90",
            field=models.IntegerField(default=0),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="age_qty_90_plus",
            field=models.IntegerField(default=0),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="age_source",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="age_synced_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
