from django.db import migrations, models


def _ensure_indexes(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        statements = [
            # map_status 单列（与模型 db_index=True 对齐；已存在则跳过）
            "CREATE INDEX oversell_ol_map_status_idx ON oversell_order_line (map_status)",
            "CREATE INDEX oversell_ol_status_deduct_idx ON oversell_order_line (status, stock_deducted)",
            "CREATE INDEX oversell_ol_local_status_idx ON oversell_order_line (local_sku, status)",
        ]
        for sql in statements:
            try:
                cursor.execute(sql)
            except Exception as exc:
                msg = str(exc).lower()
                if "duplicate" in msg or "exists" in msg or "1061" in msg:
                    continue
                raise


def _drop_indexes(apps, schema_editor):
    with schema_editor.connection.cursor() as cursor:
        for name in (
            "oversell_ol_map_status_idx",
            "oversell_ol_status_deduct_idx",
            "oversell_ol_local_status_idx",
        ):
            try:
                cursor.execute(f"DROP INDEX {name} ON oversell_order_line")
            except Exception:
                pass


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0061_finance_overview_export_record"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(_ensure_indexes, _drop_indexes),
            ],
            state_operations=[
                migrations.AlterField(
                    model_name="orderline",
                    name="map_status",
                    field=models.CharField(
                        db_index=True, default="pending", max_length=32
                    ),
                ),
                migrations.AddIndex(
                    model_name="orderline",
                    index=models.Index(
                        fields=["status", "stock_deducted"],
                        name="oversell_ol_status_deduct_idx",
                    ),
                ),
                migrations.AddIndex(
                    model_name="orderline",
                    index=models.Index(
                        fields=["local_sku", "status"],
                        name="oversell_ol_local_status_idx",
                    ),
                ),
            ],
        ),
    ]
