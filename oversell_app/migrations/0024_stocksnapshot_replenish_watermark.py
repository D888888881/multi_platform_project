from django.db import migrations, models
from django.utils import timezone


def backfill_watermarks(apps, schema_editor):
    """部署时用当前蓝舸基线初始化水位，避免历史全量被当成待补货。"""
    StockSnapshot = apps.get_model("oversell_app", "StockSnapshot")
    now = timezone.now()
    batch: list = []
    qs = StockSnapshot.objects.all().iterator(chunk_size=500)
    for obj in qs:
        seed = obj.langex_avail if obj.langex_avail is not None else obj.avail
        obj.replenish_watermark = int(seed or 0)
        obj.replenish_watermark_at = now
        batch.append(obj)
        if len(batch) >= 500:
            StockSnapshot.objects.bulk_update(
                batch, ["replenish_watermark", "replenish_watermark_at"], batch_size=500
            )
            batch = []
    if batch:
        StockSnapshot.objects.bulk_update(
            batch, ["replenish_watermark", "replenish_watermark_at"], batch_size=500
        )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0023_stocksyncjob"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="replenish_watermark",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="replenish_watermark_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill_watermarks, noop_reverse),
    ]
