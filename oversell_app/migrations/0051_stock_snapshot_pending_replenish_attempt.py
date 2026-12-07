from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0050_finance_settlement_export_job"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="pending_replenish_attempt_status",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="pending_replenish_attempt_msg",
            field=models.CharField(blank=True, default="", max_length=512),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="pending_replenish_attempt_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
