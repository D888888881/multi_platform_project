# MySQL 严格模式：0040 新增库龄列可能无列级 DEFAULT，插入未带字段时报 1364

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0040_stock_snapshot_stock_age"),
    ]

    operations = [
        migrations.RunSQL(
            sql=[
                (
                    "ALTER TABLE oversell_stock_snapshot "
                    "MODIFY COLUMN age_qty_0_30 INT NOT NULL DEFAULT 0"
                ),
                (
                    "ALTER TABLE oversell_stock_snapshot "
                    "MODIFY COLUMN age_qty_31_60 INT NOT NULL DEFAULT 0"
                ),
                (
                    "ALTER TABLE oversell_stock_snapshot "
                    "MODIFY COLUMN age_qty_61_90 INT NOT NULL DEFAULT 0"
                ),
                (
                    "ALTER TABLE oversell_stock_snapshot "
                    "MODIFY COLUMN age_qty_90_plus INT NOT NULL DEFAULT 0"
                ),
                (
                    "ALTER TABLE oversell_stock_snapshot "
                    "MODIFY COLUMN age_source VARCHAR(64) NOT NULL DEFAULT ''"
                ),
            ],
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
