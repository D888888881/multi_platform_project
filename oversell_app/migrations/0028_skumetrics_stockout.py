from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0027_stocksnapshot_oversell_budget"),
    ]

    operations = [
        migrations.AddField(
            model_name="skumetrics",
            name="is_stockout",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name="skumetrics",
            name="stockout_set_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="skumetrics",
            name="stockout_adjusted",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name="skumetrics",
            name="stockout_adjusted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
