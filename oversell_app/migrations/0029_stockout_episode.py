from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("oversell_app", "0028_skumetrics_stockout"),
    ]

    operations = [
        migrations.CreateModel(
            name="StockoutEpisode",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("local_sku", models.CharField(db_index=True, max_length=128)),
                (
                    "canonical_sku",
                    models.CharField(blank=True, db_index=True, default="", max_length=128),
                ),
                ("community_members", models.JSONField(blank=True, default=list)),
                (
                    "opened_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
                (
                    "opened_by_username",
                    models.CharField(blank=True, default="", max_length=150),
                ),
                (
                    "opened_by_display_name",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "canceled_at",
                    models.DateTimeField(blank=True, db_index=True, null=True),
                ),
                (
                    "cancel_source",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("", "未取消"),
                            ("user", "用户取消"),
                            ("system", "系统取消"),
                        ],
                        db_index=True,
                        default="",
                        max_length=16,
                    ),
                ),
                (
                    "canceled_by_username",
                    models.CharField(blank=True, default="", max_length=150),
                ),
                (
                    "canceled_by_display_name",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                ("cancel_note", models.CharField(blank=True, default="", max_length=255)),
                ("is_open", models.BooleanField(db_index=True, default=True)),
                (
                    "canceled_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="stockout_canceled",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "opened_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="stockout_opened",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "oversell_stockout_episode",
                "ordering": ["-id"],
            },
        ),
        migrations.AddIndex(
            model_name="stockoutepisode",
            index=models.Index(
                fields=["opened_by", "-opened_at"],
                name="oversell_st_opened__7a1c1e_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="stockoutepisode",
            index=models.Index(
                fields=["is_open", "canonical_sku"],
                name="oversell_st_is_open_8c2b4a_idx",
            ),
        ),
    ]
