from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0044_langex_product_source_len"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="pending_replenish_delta",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="pending_replenish_from",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="pending_replenish_to",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="pending_replenish_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="stocksyncjob",
            name="stock_source",
            field=models.CharField(
                choices=[
                    ("langex", "蓝舸"),
                    ("lingxing", "领星"),
                    ("xinhong", "芯宏"),
                    ("replenish", "待补货推送"),
                ],
                default="langex",
                max_length=16,
            ),
        ),
    ]
