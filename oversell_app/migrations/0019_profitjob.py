from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0018_stocksnapshot_langex_avail"),
    ]

    operations = [
        migrations.CreateModel(
            name="ProfitJob",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("queued", "排队中"),
                            ("running", "计算中"),
                            ("succeeded", "成功"),
                            ("failed", "失败"),
                            ("cancelled", "已取消"),
                        ],
                        db_index=True,
                        default="queued",
                        max_length=16,
                    ),
                ),
                ("start_date", models.CharField(db_index=True, max_length=16)),
                ("end_date", models.CharField(db_index=True, max_length=16)),
                ("shop_ids", models.JSONField(blank=True, default=list)),
                ("total_shops", models.PositiveIntegerField(default=0)),
                ("done_shops", models.PositiveIntegerField(default=0)),
                ("failed_shops", models.PositiveIntegerField(default=0)),
                (
                    "current_shop_id",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("message", models.CharField(blank=True, default="", max_length=512)),
                ("error", models.CharField(blank=True, default="", max_length=1024)),
                ("shop_results", models.JSONField(blank=True, default=list)),
                ("cancel_requested", models.BooleanField(default=False)),
                ("fetch_alliance", models.BooleanField(default=True)),
                ("force_full_outbound", models.BooleanField(default=False)),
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
                "db_table": "oversell_profit_job",
                "ordering": ["-id"],
                "indexes": [
                    models.Index(
                        fields=["status", "-updated_at"],
                        name="oversell_pr_status_7c0d2a_idx",
                    ),
                    models.Index(
                        fields=["-created_at"], name="oversell_pr_created_a1b2c3_idx"
                    ),
                ],
            },
        ),
    ]
