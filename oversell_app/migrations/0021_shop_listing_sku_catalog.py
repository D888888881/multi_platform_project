from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0020_last_mile_extra_and_fx_meta"),
    ]

    operations = [
        migrations.CreateModel(
            name="ShopListingSku",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("shop_id", models.CharField(db_index=True, max_length=64)),
                ("product_id", models.CharField(db_index=True, max_length=64)),
                ("sku_id", models.CharField(db_index=True, max_length=64)),
                (
                    "seller_sku",
                    models.CharField(blank=True, db_index=True, default="", max_length=256),
                ),
                ("product_title", models.CharField(blank=True, default="", max_length=512)),
                ("product_status", models.CharField(blank=True, default="", max_length=64)),
                (
                    "local_sku",
                    models.CharField(blank=True, db_index=True, default="", max_length=128),
                ),
                (
                    "match_source",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("map", "映射表"),
                            ("naming", "命名规则"),
                            ("stock", "库存精确匹配"),
                            ("unmatched", "未匹配"),
                            ("manual", "人工"),
                        ],
                        default="unmatched",
                        max_length=16,
                    ),
                ),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("api_update_time", models.BigIntegerField(blank=True, null=True)),
                ("first_seen_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "last_seen_at",
                    models.DateTimeField(db_index=True, default=django.utils.timezone.now),
                ),
                ("matched_at", models.DateTimeField(blank=True, null=True)),
                ("synced_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "oversell_shop_listing_sku",
            },
        ),
        migrations.CreateModel(
            name="ProductCatalogSyncState",
            fields=[
                ("id", models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                ("last_full_at", models.DateTimeField(blank=True, null=True)),
                ("last_incremental_at", models.DateTimeField(blank=True, null=True)),
                ("last_mode", models.CharField(blank=True, default="", max_length=16)),
                ("last_ok", models.BooleanField(default=False)),
                ("last_stats", models.JSONField(blank=True, default=dict)),
                ("last_error", models.CharField(blank=True, default="", max_length=512)),
                ("watermark_ts", models.BigIntegerField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "oversell_product_catalog_sync_state",
            },
        ),
        migrations.AddConstraint(
            model_name="shoplistingsku",
            constraint=models.UniqueConstraint(
                fields=("shop_id", "product_id", "sku_id"),
                name="uniq_shop_listing_sku",
            ),
        ),
        migrations.AddIndex(
            model_name="shoplistingsku",
            index=models.Index(
                fields=["local_sku", "is_active"],
                name="oversell_sh_local_s_7c1a2b_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="shoplistingsku",
            index=models.Index(
                fields=["shop_id", "seller_sku"],
                name="oversell_sh_shop_id_9e4d1c_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="shoplistingsku",
            index=models.Index(
                fields=["shop_id", "is_active"],
                name="oversell_sh_shop_id_2a8f3e_idx",
            ),
        ),
    ]
