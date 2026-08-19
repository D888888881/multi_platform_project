from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0009_skumetrics_clearance_status"),
    ]

    operations = [
        migrations.CreateModel(
            name="ProfitFormulaConfig",
            fields=[
                ("id", models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                ("exchange_rate", models.FloatField(default=0.392126107756254)),
                ("refund_rate", models.FloatField(default=0.02)),
                ("platform_commission_rate", models.FloatField(default=0.06)),
                ("last_mile_rate", models.FloatField(default=0.08)),
                ("ad_shop_rate", models.FloatField(default=0.08)),
                ("iva_rate", models.FloatField(default=0.08)),
                ("isr_rate", models.FloatField(default=0.025)),
                ("tax_divisor", models.FloatField(default=1.16)),
                ("wh2_storage_rate", models.FloatField(default=0.03)),
                ("wh3_storage_rate", models.FloatField(default=0.03)),
                ("version_label", models.CharField(blank=True, default="v1", max_length=32)),
                ("note", models.CharField(blank=True, default="", max_length=255)),
                ("updated_by", models.CharField(blank=True, default="", max_length=64)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "oversell_profit_formula_config",
            },
        ),
    ]
