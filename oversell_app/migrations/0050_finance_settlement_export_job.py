from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0049_stock_zero_event"),
    ]

    operations = [
        migrations.CreateModel(
            name="FinanceSettlementExportJob",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("queued", "排队中"),
                            ("running", "导出中"),
                            ("succeeded", "成功"),
                            ("failed", "失败"),
                            ("cancelled", "已取消"),
                        ],
                        db_index=True,
                        default="queued",
                        max_length=16,
                    ),
                ),
                ("is_all_shops", models.BooleanField(db_index=True, default=False)),
                (
                    "shop_id",
                    models.CharField(
                        blank=True, db_index=True, default="", max_length=64
                    ),
                ),
                ("settle_start", models.CharField(db_index=True, max_length=16)),
                ("settle_end", models.CharField(db_index=True, max_length=16)),
                ("shop_ids", models.JSONField(blank=True, default=list)),
                ("total_shops", models.PositiveIntegerField(default=0)),
                ("done_shops", models.PositiveIntegerField(default=0)),
                ("failed_shops", models.PositiveIntegerField(default=0)),
                ("total_statements", models.PositiveIntegerField(default=0)),
                ("done_statements", models.PositiveIntegerField(default=0)),
                (
                    "current_shop_id",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("row_count", models.PositiveIntegerField(default=0)),
                ("total_amount", models.FloatField(default=0)),
                (
                    "currency",
                    models.CharField(blank=True, default="MXN", max_length=16),
                ),
                ("file_path", models.CharField(blank=True, default="", max_length=512)),
                ("warnings", models.JSONField(blank=True, default=list)),
                ("message", models.CharField(blank=True, default="", max_length=512)),
                ("error", models.CharField(blank=True, default="", max_length=1024)),
                (
                    "reused_from_job_id",
                    models.BigIntegerField(blank=True, db_index=True, null=True),
                ),
                ("force_refresh", models.BooleanField(default=False)),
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
                    models.PositiveIntegerField(
                        blank=True, db_index=True, null=True
                    ),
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
                "db_table": "oversell_finance_settlement_export_job",
                "ordering": ["-id"],
                "indexes": [
                    models.Index(
                        fields=[
                            "is_all_shops",
                            "settle_start",
                            "settle_end",
                            "status",
                            "-id",
                        ],
                        name="fin_settle_job_lookup_idx",
                    ),
                    models.Index(
                        fields=["status", "-updated_at"],
                        name="fin_settle_job_st_upd_idx",
                    ),
                    models.Index(
                        fields=["-created_at"], name="fin_settle_job_created_idx"
                    ),
                ],
            },
        ),
    ]
