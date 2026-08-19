from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0022_storage_rate_2pct_all_warehouses"),
    ]

    operations = [
        migrations.CreateModel(
            name="StockSyncJob",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("queued", "排队中"),
                            ("running", "同步中"),
                            ("succeeded", "成功"),
                            ("failed", "失败"),
                            ("cancelled", "已取消"),
                        ],
                        db_index=True,
                        default="queued",
                        max_length=16,
                    ),
                ),
                (
                    "phase",
                    models.CharField(blank=True, default="queued", max_length=16),
                ),
                ("progress_pct", models.FloatField(default=0.0)),
                ("total_units", models.PositiveIntegerField(default=0)),
                ("done_units", models.PositiveIntegerField(default=0)),
                ("force", models.BooleanField(default=True)),
                ("skip_replenish", models.BooleanField(default=True)),
                ("recompute", models.BooleanField(default=True)),
                (
                    "trigger",
                    models.CharField(blank=True, default="portal", max_length=32),
                ),
                ("message", models.CharField(blank=True, default="", max_length=512)),
                ("error", models.CharField(blank=True, default="", max_length=1024)),
                ("result", models.JSONField(blank=True, default=dict)),
                ("cancel_requested", models.BooleanField(default=False)),
                (
                    "celery_task_id",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "created_by",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "created_by_user_id",
                    models.PositiveIntegerField(blank=True, db_index=True, null=True),
                ),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                (
                    "created_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
            ],
            options={
                "db_table": "oversell_stock_sync_job",
                "ordering": ["-id"],
                "indexes": [
                    models.Index(
                        fields=["status", "-updated_at"],
                        name="oversell_st_status_8a1c2d_idx",
                    ),
                    models.Index(
                        fields=["-created_at"], name="oversell_st_created_9b3e4f_idx"
                    ),
                ],
            },
        ),
    ]
