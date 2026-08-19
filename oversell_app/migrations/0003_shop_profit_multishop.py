# Generated manually — rebuild MapSellerSku PK + shop/profit fields

import django.utils.timezone
from django.db import migrations, models


def rebuild_map_seller_sku(apps, schema_editor):
    """seller_sku PK → auto id + (shop_id, seller_sku) unique."""
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS oversell_map_seller_sku_new (
                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                shop_id VARCHAR(64) NOT NULL DEFAULT 'default',
                seller_sku VARCHAR(128) NOT NULL,
                local_sku VARCHAR(128) NOT NULL,
                hits INT NOT NULL DEFAULT 1,
                updated_at DATETIME(6) NOT NULL,
                UNIQUE KEY uniq_shop_seller_sku (shop_id, seller_sku),
                KEY oversell_map_seller_sku_shop_id (shop_id),
                KEY oversell_map_seller_sku_seller_sku (seller_sku)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        cursor.execute(
            """
            INSERT IGNORE INTO oversell_map_seller_sku_new
                (shop_id, seller_sku, local_sku, hits, updated_at)
            SELECT 'default', seller_sku, local_sku, hits, updated_at
            FROM oversell_map_seller_sku
            """
        )
        cursor.execute("DROP TABLE oversell_map_seller_sku")
        cursor.execute(
            "RENAME TABLE oversell_map_seller_sku_new TO oversell_map_seller_sku"
        )


def seed_default_shop(apps, schema_editor):
    Shop = apps.get_model("oversell_app", "Shop")
    Shop.objects.get_or_create(
        shop_id="default",
        defaults={
            "platform": "tiktok",
            "name": "默认店铺",
            "enabled": True,
            "timezone_offset_hours": -6,
        },
    )


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0002_stockdeductionlog_orderline_stock_deducted_and_more"),
    ]

    operations = [
        # Shop / ProfitOrder may already exist from a partially applied run
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name="Shop",
                    fields=[
                        (
                            "shop_id",
                            models.CharField(
                                max_length=64, primary_key=True, serialize=False
                            ),
                        ),
                        (
                            "platform",
                            models.CharField(
                                db_index=True, default="tiktok", max_length=16
                            ),
                        ),
                        (
                            "name",
                            models.CharField(blank=True, default="", max_length=128),
                        ),
                        (
                            "enabled",
                            models.BooleanField(db_index=True, default=True),
                        ),
                        (
                            "tiktok_shop_cipher",
                            models.CharField(blank=True, default="", max_length=512),
                        ),
                        ("access_token", models.TextField(blank=True, default="")),
                        ("refresh_token", models.TextField(blank=True, default="")),
                        ("timezone_offset_hours", models.IntegerField(default=-6)),
                        (
                            "created_at",
                            models.DateTimeField(default=django.utils.timezone.now),
                        ),
                        (
                            "updated_at",
                            models.DateTimeField(default=django.utils.timezone.now),
                        ),
                    ],
                    options={"db_table": "oversell_shop"},
                ),
                migrations.CreateModel(
                    name="ProfitOrder",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                primary_key=True, serialize=False
                            ),
                        ),
                        ("shop_id", models.CharField(db_index=True, max_length=64)),
                        ("order_id", models.CharField(db_index=True, max_length=64)),
                        (
                            "seller_sku",
                            models.CharField(blank=True, default="", max_length=128),
                        ),
                        (
                            "local_sku",
                            models.CharField(blank=True, default="", max_length=128),
                        ),
                        ("qty", models.IntegerField(default=1)),
                        (
                            "status",
                            models.CharField(blank=True, default="", max_length=64),
                        ),
                        (
                            "create_time",
                            models.CharField(blank=True, default="", max_length=32),
                        ),
                        (
                            "create_date",
                            models.CharField(
                                blank=True,
                                db_index=True,
                                default="",
                                max_length=16,
                            ),
                        ),
                        (
                            "tracking_id",
                            models.CharField(blank=True, default="", max_length=128),
                        ),
                        (
                            "product_name",
                            models.CharField(blank=True, default="", max_length=512),
                        ),
                        (
                            "warehouse",
                            models.CharField(blank=True, default="", max_length=64),
                        ),
                        ("origin_sale_price_mxn", models.FloatField(default=0)),
                        ("seller_discount_mxn", models.FloatField(default=0)),
                        ("net_sales_mxn", models.FloatField(default=0)),
                        ("sales", models.FloatField(default=0)),
                        ("refund", models.FloatField(default=0)),
                        ("platform_commission", models.FloatField(default=0)),
                        ("influencer_commission", models.FloatField(default=0)),
                        ("influencer_ad_commission", models.FloatField(default=0)),
                        ("last_mile_fee", models.FloatField(default=0)),
                        ("iva_tax", models.FloatField(default=0)),
                        ("isr_tax", models.FloatField(default=0)),
                        ("platform_net_receipt", models.FloatField(default=0)),
                        ("ad_fee", models.FloatField(default=0)),
                        ("warehouse_op_fee", models.FloatField(default=0)),
                        ("warehouse_storage_fee", models.FloatField(default=0)),
                        ("purchase_cost_total", models.FloatField(default=0)),
                        ("headway_cost_total", models.FloatField(default=0)),
                        ("gross_profit", models.FloatField(default=0)),
                        (
                            "calc_version",
                            models.CharField(blank=True, default="v1", max_length=32),
                        ),
                        (
                            "computed_at",
                            models.DateTimeField(default=django.utils.timezone.now),
                        ),
                        (
                            "updated_at",
                            models.DateTimeField(default=django.utils.timezone.now),
                        ),
                    ],
                    options={"db_table": "oversell_profit_order"},
                ),
            ],
            database_operations=[
                migrations.RunSQL(
                    sql="""
                    CREATE TABLE IF NOT EXISTS oversell_shop (
                        shop_id VARCHAR(64) NOT NULL PRIMARY KEY,
                        platform VARCHAR(16) NOT NULL DEFAULT 'tiktok',
                        name VARCHAR(128) NOT NULL DEFAULT '',
                        enabled TINYINT(1) NOT NULL DEFAULT 1,
                        tiktok_shop_cipher VARCHAR(512) NOT NULL DEFAULT '',
                        access_token LONGTEXT NOT NULL,
                        refresh_token LONGTEXT NOT NULL,
                        timezone_offset_hours INT NOT NULL DEFAULT -6,
                        created_at DATETIME(6) NOT NULL,
                        updated_at DATETIME(6) NOT NULL,
                        KEY oversell_shop_platform (platform),
                        KEY oversell_shop_enabled (enabled)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                    """,
                    reverse_sql="DROP TABLE IF EXISTS oversell_shop;",
                ),
                migrations.RunSQL(
                    sql="""
                    CREATE TABLE IF NOT EXISTS oversell_profit_order (
                        id BIGINT AUTO_INCREMENT PRIMARY KEY,
                        shop_id VARCHAR(64) NOT NULL,
                        order_id VARCHAR(64) NOT NULL,
                        seller_sku VARCHAR(128) NOT NULL DEFAULT '',
                        local_sku VARCHAR(128) NOT NULL DEFAULT '',
                        qty INT NOT NULL DEFAULT 1,
                        status VARCHAR(64) NOT NULL DEFAULT '',
                        create_time VARCHAR(32) NOT NULL DEFAULT '',
                        create_date VARCHAR(16) NOT NULL DEFAULT '',
                        tracking_id VARCHAR(128) NOT NULL DEFAULT '',
                        product_name VARCHAR(512) NOT NULL DEFAULT '',
                        warehouse VARCHAR(64) NOT NULL DEFAULT '',
                        origin_sale_price_mxn DOUBLE NOT NULL DEFAULT 0,
                        seller_discount_mxn DOUBLE NOT NULL DEFAULT 0,
                        net_sales_mxn DOUBLE NOT NULL DEFAULT 0,
                        sales DOUBLE NOT NULL DEFAULT 0,
                        refund DOUBLE NOT NULL DEFAULT 0,
                        platform_commission DOUBLE NOT NULL DEFAULT 0,
                        influencer_commission DOUBLE NOT NULL DEFAULT 0,
                        influencer_ad_commission DOUBLE NOT NULL DEFAULT 0,
                        last_mile_fee DOUBLE NOT NULL DEFAULT 0,
                        iva_tax DOUBLE NOT NULL DEFAULT 0,
                        isr_tax DOUBLE NOT NULL DEFAULT 0,
                        platform_net_receipt DOUBLE NOT NULL DEFAULT 0,
                        ad_fee DOUBLE NOT NULL DEFAULT 0,
                        warehouse_op_fee DOUBLE NOT NULL DEFAULT 0,
                        warehouse_storage_fee DOUBLE NOT NULL DEFAULT 0,
                        purchase_cost_total DOUBLE NOT NULL DEFAULT 0,
                        headway_cost_total DOUBLE NOT NULL DEFAULT 0,
                        gross_profit DOUBLE NOT NULL DEFAULT 0,
                        calc_version VARCHAR(32) NOT NULL DEFAULT 'v1',
                        computed_at DATETIME(6) NOT NULL,
                        updated_at DATETIME(6) NOT NULL,
                        UNIQUE KEY uniq_shop_profit_order (shop_id, order_id),
                        KEY oversell_pr_shop_id_create (shop_id, create_date),
                        KEY oversell_pr_shop_id_gp (shop_id, gross_profit),
                        KEY oversell_profit_order_shop_id (shop_id),
                        KEY oversell_profit_order_order_id (order_id),
                        KEY oversell_profit_order_create_date (create_date)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                    """,
                    reverse_sql="DROP TABLE IF EXISTS oversell_profit_order;",
                ),
            ],
        ),
        migrations.AddField(
            model_name="orderline",
            name="origin_sale_price_mxn",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="orderline",
            name="seller_discount_mxn",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="orderline",
            name="shop_id",
            field=models.CharField(db_index=True, default="default", max_length=64),
        ),
        migrations.AlterField(
            model_name="runcursor",
            name="key",
            field=models.CharField(max_length=128, primary_key=True, serialize=False),
        ),
        migrations.AddIndex(
            model_name="orderline",
            index=models.Index(
                fields=["shop_id", "create_date"],
                name="oversell_or_shop_id_b5af55_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="orderline",
            index=models.Index(
                fields=["shop_id", "order_id"],
                name="oversell_or_shop_id_32bb15_idx",
            ),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.DeleteModel(name="MapSellerSku"),
                migrations.CreateModel(
                    name="MapSellerSku",
                    fields=[
                        (
                            "id",
                            models.BigAutoField(
                                primary_key=True, serialize=False
                            ),
                        ),
                        (
                            "shop_id",
                            models.CharField(
                                db_index=True, default="default", max_length=64
                            ),
                        ),
                        (
                            "seller_sku",
                            models.CharField(db_index=True, max_length=128),
                        ),
                        ("local_sku", models.CharField(max_length=128)),
                        ("hits", models.IntegerField(default=1)),
                        (
                            "updated_at",
                            models.DateTimeField(default=django.utils.timezone.now),
                        ),
                    ],
                    options={"db_table": "oversell_map_seller_sku"},
                ),
                migrations.AddConstraint(
                    model_name="mapsellersku",
                    constraint=models.UniqueConstraint(
                        fields=("shop_id", "seller_sku"),
                        name="uniq_shop_seller_sku",
                    ),
                ),
            ],
            database_operations=[
                migrations.RunPython(rebuild_map_seller_sku, migrations.RunPython.noop),
            ],
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddConstraint(
                    model_name="profitorder",
                    constraint=models.UniqueConstraint(
                        fields=("shop_id", "order_id"),
                        name="uniq_shop_profit_order",
                    ),
                ),
                migrations.AddIndex(
                    model_name="profitorder",
                    index=models.Index(
                        fields=["shop_id", "create_date"],
                        name="oversell_pr_shop_id_81a9a7_idx",
                    ),
                ),
                migrations.AddIndex(
                    model_name="profitorder",
                    index=models.Index(
                        fields=["shop_id", "gross_profit"],
                        name="oversell_pr_shop_id_a38a19_idx",
                    ),
                ),
            ],
            database_operations=[],
        ),
        migrations.RunPython(seed_default_shop, migrations.RunPython.noop),
    ]
