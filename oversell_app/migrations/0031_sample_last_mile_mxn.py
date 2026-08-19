from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0030_langex_product"),
    ]

    operations = [
        migrations.AddField(
            model_name="profitformulaconfig",
            name="sample_last_mile_mxn",
            field=models.FloatField(
                default=49.0,
                help_text="样品订单固定尾程(MXN)，计算毛利/销售额成本时扣减",
            ),
        ),
    ]
