# Fix MySQL: ordered_local_sku NOT NULL without DEFAULT caused 1364 errors

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("oversell_app", "0015_listing_inventory_cache"),
    ]

    operations = [
        migrations.AlterField(
            model_name="stockdeductionlog",
            name="ordered_local_sku",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
        migrations.RunSQL(
            sql=(
                "ALTER TABLE oversell_stock_deduction_log "
                "MODIFY COLUMN ordered_local_sku VARCHAR(128) NOT NULL DEFAULT ''"
            ),
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
