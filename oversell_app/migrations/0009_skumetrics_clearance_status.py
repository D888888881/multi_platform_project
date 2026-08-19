from django.db import migrations, models


def remap_qingwei_to_zhixiao(apps, schema_editor):
    SkuMetrics = apps.get_model("oversell_app", "SkuMetrics")
    SkuMetrics.objects.filter(sales_tag="清尾").update(sales_tag="滞销")


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("oversell_app", "0008_profitcomputerun_trigger"),
    ]

    operations = [
        migrations.AddField(
            model_name="skumetrics",
            name="is_clearance",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name="skumetrics",
            name="clearance_set_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(remap_qingwei_to_zhixiao, noop_reverse),
    ]
