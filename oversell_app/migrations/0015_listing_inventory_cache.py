# Generated manually

from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("oversell_app", "0014_sku_alias_and_naming"),
    ]

    operations = [
        migrations.CreateModel(
            name="ListingInventoryCache",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("shop_id", models.CharField(db_index=True, max_length=64)),
                ("product_id", models.CharField(db_index=True, max_length=64)),
                ("sku_id", models.CharField(db_index=True, max_length=64)),
                ("inventory", models.IntegerField(blank=True, null=True)),
                (
                    "product_status",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("error", models.CharField(blank=True, default="", max_length=512)),
                (
                    "fetched_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
            ],
            options={
                "db_table": "oversell_listing_inventory_cache",
            },
        ),
        migrations.AddConstraint(
            model_name="listinginventorycache",
            constraint=models.UniqueConstraint(
                fields=("shop_id", "product_id", "sku_id"),
                name="uniq_listing_inv_cache",
            ),
        ),
        migrations.AddIndex(
            model_name="listinginventorycache",
            index=models.Index(
                fields=["shop_id", "product_id"],
                name="oversell_li_shop_id_7c0a1e_idx",
            ),
        ),
    ]
