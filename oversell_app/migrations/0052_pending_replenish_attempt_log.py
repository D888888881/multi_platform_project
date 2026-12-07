from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0051_stock_snapshot_pending_replenish_attempt"),
    ]

    operations = [
        migrations.CreateModel(
            name="PendingReplenishAttemptLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("local_sku", models.CharField(db_index=True, max_length=128)),
                ("executed_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("status", models.CharField(max_length=16)),
                ("message", models.CharField(blank=True, default="", max_length=512)),
                ("delta", models.IntegerField(blank=True, null=True)),
                ("from_langex", models.IntegerField(blank=True, null=True)),
                ("to_langex", models.IntegerField(blank=True, null=True)),
                ("success_link_count", models.IntegerField(blank=True, null=True)),
                ("job_id", models.IntegerField(blank=True, null=True)),
                ("dry_run", models.BooleanField(default=False)),
            ],
            options={
                "db_table": "oversell_pending_replenish_attempt_log",
                "ordering": ["-executed_at", "-id"],
            },
        ),
    ]
