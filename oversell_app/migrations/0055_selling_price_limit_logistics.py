from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0054_profit_order_cost_parts"),
    ]

    operations = [
        migrations.CreateModel(
            name="SkuSellingPriceLimit",
            fields=[
                ("local_sku", models.CharField(max_length=128, primary_key=True, serialize=False)),
                ("multi_sku", models.CharField(blank=True, db_index=True, default="", max_length=128)),
                ("tk_sku", models.CharField(blank=True, db_index=True, default="", max_length=128)),
                ("supplier_sku", models.CharField(blank=True, default="", max_length=128)),
                ("product_name", models.CharField(blank=True, default="", max_length=512)),
                ("project_group", models.CharField(blank=True, db_index=True, default="", max_length=64)),
                ("status", models.CharField(blank=True, db_index=True, default="", max_length=64)),
                ("in_transit_qty", models.IntegerField(blank=True, null=True)),
                ("selling_price_mxn", models.FloatField(blank=True, db_index=True, null=True)),
                ("cost_cny", models.FloatField(blank=True, null=True)),
                (
                    "source",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("feishu", "飞书"),
                            ("upload", "上传"),
                            ("portal", "门户"),
                        ],
                        default="feishu",
                        max_length=16,
                    ),
                ),
                ("row_hash", models.CharField(blank=True, default="", max_length=64)),
                ("synced_at", models.DateTimeField(blank=True, null=True)),
                ("updated_by", models.CharField(blank=True, default="", max_length=64)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "oversell_sku_selling_price_limit",
                "ordering": ["local_sku"],
            },
        ),
        migrations.CreateModel(
            name="SkuLogisticsShipment",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("local_sku", models.CharField(blank=True, db_index=True, default="", max_length=128)),
                ("raw_sku", models.CharField(blank=True, db_index=True, default="", max_length=128)),
                ("product_name", models.CharField(blank=True, default="", max_length=512)),
                ("batch_date", models.DateField(blank=True, db_index=True, null=True)),
                ("depart_at", models.DateField(blank=True, db_index=True, null=True)),
                ("eta_at", models.DateField(blank=True, db_index=True, null=True)),
                ("eta_from_sheet", models.DateField(blank=True, null=True)),
                ("eta_is_default", models.BooleanField(default=True)),
                ("qty", models.FloatField(blank=True, null=True)),
                ("piece_qty", models.FloatField(blank=True, null=True)),
                ("weight_kg", models.FloatField(blank=True, null=True)),
                ("volume_m3", models.FloatField(blank=True, null=True)),
                ("remark", models.CharField(blank=True, default="", max_length=512)),
                ("source", models.CharField(blank=True, default="feishu", max_length=16)),
                (
                    "feishu_row_key",
                    models.CharField(blank=True, default="", max_length=128, unique=True),
                ),
                ("synced_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "oversell_sku_logistics_shipment",
                "ordering": ["-depart_at", "-id"],
            },
        ),
        migrations.CreateModel(
            name="SellingPriceSyncState",
            fields=[
                ("source_key", models.CharField(max_length=32, primary_key=True, serialize=False)),
                ("spreadsheet_token", models.CharField(blank=True, default="", max_length=128)),
                ("sheet_id", models.CharField(blank=True, default="", max_length=64)),
                ("last_ok", models.BooleanField(default=False)),
                ("last_started_at", models.DateTimeField(blank=True, null=True)),
                ("last_finished_at", models.DateTimeField(blank=True, null=True)),
                ("last_row_count", models.IntegerField(default=0)),
                ("last_upserted", models.IntegerField(default=0)),
                ("last_error", models.CharField(blank=True, default="", max_length=1024)),
                ("last_stats", models.JSONField(blank=True, default=dict)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "oversell_selling_price_sync_state",
            },
        ),
        migrations.AddIndex(
            model_name="skusellingpricelimit",
            index=models.Index(
                fields=["project_group", "status"],
                name="oversell_sk_project_7c0f0c_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="skusellingpricelimit",
            index=models.Index(fields=["-synced_at"], name="oversell_sk_synced__3c9a1d_idx"),
        ),
        migrations.AddIndex(
            model_name="skulogisticsshipment",
            index=models.Index(
                fields=["local_sku", "eta_at"],
                name="oversell_sk_local_s_8a2b1e_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="skulogisticsshipment",
            index=models.Index(fields=["depart_at"], name="oversell_sk_depart__4d2e9a_idx"),
        ),
        migrations.AddIndex(
            model_name="skulogisticsshipment",
            index=models.Index(fields=["-synced_at"], name="oversell_sk_synced__9f1c2b_idx"),
        ),
    ]
