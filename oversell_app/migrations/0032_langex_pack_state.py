# Generated manually — langex pack state on profit + tracking map

from django.db import migrations, models


def clear_outbound_coverage(apps, schema_editor):
    """清空蓝舸出库覆盖游标，下次毛利重算会重拉出库以带回 state。"""
    Cursor = apps.get_model("oversell_app", "RunCursor")
    Cursor.objects.filter(key="profit_langex_outbound_coverage").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0031_sample_last_mile_mxn"),
    ]

    operations = [
        migrations.AddField(
            model_name="maptracking",
            name="pack_state",
            field=models.CharField(max_length=32, blank=True, default=""),
        ),
        migrations.AddField(
            model_name="profitorder",
            name="langex_pack_state",
            field=models.CharField(
                blank=True, db_index=True, default="", max_length=32
            ),
        ),
        migrations.RunPython(clear_outbound_coverage, migrations.RunPython.noop),
    ]
