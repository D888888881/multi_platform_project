from django.db import migrations, models


def _set_storage_2pct(apps, schema_editor):
    ProfitFormulaConfig = apps.get_model("oversell_app", "ProfitFormulaConfig")
    ProfitFormulaConfig.objects.filter(pk=1).update(
        wh2_storage_rate=0.02,
        wh3_storage_rate=0.02,
    )


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0021_shop_listing_sku_catalog"),
    ]

    operations = [
        migrations.AlterField(
            model_name="profitformulaconfig",
            name="wh2_storage_rate",
            field=models.FloatField(default=0.02),
        ),
        migrations.AlterField(
            model_name="profitformulaconfig",
            name="wh3_storage_rate",
            field=models.FloatField(default=0.02),
        ),
        migrations.RunPython(_set_storage_2pct, migrations.RunPython.noop),
    ]
