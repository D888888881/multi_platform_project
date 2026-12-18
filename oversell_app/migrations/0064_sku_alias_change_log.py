import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("oversell_app", "0063_maptracking_outbound_warehouse"),
    ]

    operations = [
        migrations.CreateModel(
            name="SkuAliasChangeLog",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "change_type",
                    models.CharField(
                        choices=[
                            ("add", "新增"),
                            ("modify", "修改"),
                            ("remove", "删除"),
                            ("baseline", "首次覆盖"),
                        ],
                        db_index=True,
                        max_length=16,
                    ),
                ),
                (
                    "canonical_sku",
                    models.CharField(blank=True, db_index=True, default="", max_length=128),
                ),
                ("before", models.JSONField(blank=True, default=list)),
                ("after", models.JSONField(blank=True, default=list)),
                ("summary", models.CharField(blank=True, default="", max_length=512)),
                (
                    "created_at",
                    models.DateTimeField(db_index=True, default=django.utils.timezone.now),
                ),
            ],
            options={"db_table": "oversell_sku_alias_change_log", "ordering": ["-id"]},
        ),
        migrations.CreateModel(
            name="SkuAliasSyncState",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        default=1, primary_key=True, serialize=False
                    ),
                ),
                ("last_seen_log_id", models.BigIntegerField(default=0)),
                ("baseline_done", models.BooleanField(default=False)),
                ("last_ok", models.BooleanField(blank=True, null=True)),
                ("last_started_at", models.DateTimeField(blank=True, null=True)),
                ("last_finished_at", models.DateTimeField(blank=True, null=True)),
                ("last_error", models.TextField(blank=True, default="")),
                ("last_stats", models.JSONField(blank=True, default=dict)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={"db_table": "oversell_sku_alias_sync_state"},
        ),
    ]
