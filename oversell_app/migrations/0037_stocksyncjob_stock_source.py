from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0036_stock_snapshot_lingxing_avail"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksyncjob",
            name="stock_source",
            field=models.CharField(
                choices=[
                    ("langex", "蓝舸"),
                    ("lingxing", "领星"),
                ],
                default="langex",
                max_length=16,
            ),
        ),
    ]
