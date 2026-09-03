from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("oversell_app", "0037_stocksyncjob_stock_source"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="xinhong_avail",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="stocksyncjob",
            name="stock_source",
            field=models.CharField(
                choices=(
                    ("langex", "蓝舸"),
                    ("lingxing", "领星"),
                    ("xinhong", "芯宏"),
                ),
                default="langex",
                max_length=16,
            ),
        ),
    ]
