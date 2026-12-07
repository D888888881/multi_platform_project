from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0048_pending_add_inv_scan"),
    ]

    operations = [
        migrations.CreateModel(
            name="StockZeroEvent",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("local_sku", models.CharField(db_index=True, max_length=128)),
                (
                    "canonical_sku",
                    models.CharField(blank=True, db_index=True, default="", max_length=128),
                ),
                ("community_members", models.JSONField(blank=True, default=list)),
                ("prev_avail", models.IntegerField(default=0)),
                ("current_avail", models.IntegerField(default=0)),
                (
                    "zeroed_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
                ("event_date", models.DateField(db_index=True)),
                ("is_open", models.BooleanField(db_index=True, default=True)),
                ("restocked_at", models.DateTimeField(blank=True, null=True)),
                ("adjusted_at", models.DateTimeField(blank=True, null=True)),
                ("todo_seen", models.BooleanField(db_index=True, default=False)),
                (
                    "created_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
            ],
            options={
                "db_table": "oversell_stock_zero_event",
                "ordering": ["-zeroed_at", "-id"],
                "indexes": [
                    models.Index(
                        fields=["event_date", "-zeroed_at"],
                        name="oversell_st_event_d_8a1f0d_idx",
                    ),
                    models.Index(
                        fields=["is_open", "todo_seen", "-zeroed_at"],
                        name="oversell_st_is_open_4c2b9e_idx",
                    ),
                ],
            },
        ),
    ]
