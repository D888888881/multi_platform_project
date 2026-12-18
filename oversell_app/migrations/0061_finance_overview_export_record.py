from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0060_listing_price_cache"),
    ]

    operations = [
        migrations.CreateModel(
            name="FinanceOverviewExportRecord",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("overview", "全店汇总导出"),
                            ("unsettled", "未结算明细导出"),
                        ],
                        db_index=True,
                        default="overview",
                        max_length=16,
                    ),
                ),
                ("start", models.CharField(blank=True, default="", max_length=16)),
                ("end", models.CharField(blank=True, default="", max_length=16)),
                (
                    "shop_id",
                    models.CharField(
                        blank=True, db_index=True, default="", max_length=64
                    ),
                ),
                ("shop_count", models.PositiveIntegerField(default=0)),
                ("filename", models.CharField(blank=True, default="", max_length=255)),
                ("file_path", models.CharField(blank=True, default="", max_length=512)),
                ("file_size", models.PositiveIntegerField(default=0)),
                ("warnings", models.JSONField(blank=True, default=list)),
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
                (
                    "created_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
            ],
            options={
                "db_table": "oversell_finance_overview_export_record",
                "ordering": ["-id"],
                "indexes": [
                    models.Index(
                        fields=["-created_at"], name="fin_ov_exp_created_idx"
                    ),
                    models.Index(
                        fields=["kind", "-created_at"], name="fin_ov_exp_kind_idx"
                    ),
                    models.Index(
                        fields=["created_by_user_id", "-created_at"],
                        name="fin_ov_exp_user_idx",
                    ),
                ],
            },
        ),
    ]
