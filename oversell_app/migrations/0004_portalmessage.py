# Generated manually for PortalMessage

from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0003_shop_profit_multishop"),
    ]

    operations = [
        migrations.CreateModel(
            name="PortalMessage",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                (
                    "shop_id",
                    models.CharField(db_index=True, default="default", max_length=64),
                ),
                ("msg_type", models.CharField(db_index=True, max_length=16)),
                (
                    "category",
                    models.CharField(db_index=True, default="oversell", max_length=32),
                ),
                ("level", models.CharField(blank=True, default="", max_length=32)),
                ("title", models.CharField(blank=True, default="", max_length=256)),
                ("body", models.TextField(blank=True, default="")),
                (
                    "local_sku",
                    models.CharField(blank=True, db_index=True, default="", max_length=128),
                ),
                ("action_code", models.CharField(blank=True, default="", max_length=64)),
                ("payload", models.JSONField(blank=True, default=dict)),
                (
                    "status",
                    models.CharField(
                        db_index=True, default="unread", max_length=16
                    ),
                ),
                ("action_log_id", models.BigIntegerField(blank=True, null=True)),
                (
                    "created_at",
                    models.DateTimeField(
                        db_index=True, default=django.utils.timezone.now
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                ("executed_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "oversell_portal_message",
                "ordering": ["-id"],
            },
        ),
        migrations.AddIndex(
            model_name="portalmessage",
            index=models.Index(
                fields=["shop_id", "status"], name="oversell_po_shop_id_status_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="portalmessage",
            index=models.Index(
                fields=["shop_id", "msg_type", "status"],
                name="oversell_po_shop_msg_st_idx",
            ),
        ),
    ]
