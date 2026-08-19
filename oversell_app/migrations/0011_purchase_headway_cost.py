# Generated manually for PurchaseHeadwayCost

from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0010_profit_formula_config"),
    ]

    operations = [
        migrations.CreateModel(
            name="PurchaseHeadwayCost",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("local_sku", models.CharField(db_index=True, max_length=128, unique=True)),
                ("platform", models.CharField(blank=True, default="", max_length=64)),
                ("purchase_price", models.FloatField(default=0)),
                ("headway_price", models.FloatField(default=0)),
                ("updated_by", models.CharField(blank=True, default="", max_length=64)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "oversell_purchase_headway_cost",
                "ordering": ["local_sku"],
            },
        ),
        migrations.AddIndex(
            model_name="purchaseheadwaycost",
            index=models.Index(fields=["-updated_at"], name="oversell_pu_updated_0a1b2c_idx"),
        ),
    ]
