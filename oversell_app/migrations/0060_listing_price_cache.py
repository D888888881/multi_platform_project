from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0059_pricing_rule_config"),
    ]

    operations = [
        migrations.CreateModel(
            name="ListingPriceCache",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("shop_id", models.CharField(db_index=True, max_length=64)),
                ("product_id", models.CharField(db_index=True, max_length=64)),
                ("sku_id", models.CharField(db_index=True, max_length=64)),
                (
                    "local_sku",
                    models.CharField(blank=True, db_index=True, default="", max_length=128),
                ),
                ("price_mxn", models.FloatField(blank=True, null=True)),
                (
                    "currency",
                    models.CharField(blank=True, default="MXN", max_length=8),
                ),
                (
                    "error",
                    models.CharField(blank=True, default="", max_length=512),
                ),
                (
                    "fetched_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
            ],
            options={
                "db_table": "oversell_listing_price_cache",
            },
        ),
        migrations.AddConstraint(
            model_name="listingpricecache",
            constraint=models.UniqueConstraint(
                fields=("shop_id", "product_id", "sku_id"),
                name="uniq_listing_price_cache",
            ),
        ),
        migrations.AddIndex(
            model_name="listingpricecache",
            index=models.Index(
                fields=["local_sku", "fetched_at"],
                name="os_lprice_sku_fetched_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="listingpricecache",
            index=models.Index(
                fields=["shop_id", "product_id"],
                name="os_lprice_shop_prod_idx",
            ),
        ),
    ]
