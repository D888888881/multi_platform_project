# Generated manually

from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0029_stockout_episode"),
    ]

    operations = [
        migrations.CreateModel(
            name="LangexProduct",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("local_sku", models.CharField(db_index=True, max_length=128, unique=True)),
                ("product_name", models.CharField(blank=True, default="", max_length=512)),
                ("weight_kg", models.FloatField(default=0)),
                ("length_cm", models.FloatField(default=0)),
                ("width_cm", models.FloatField(default=0)),
                ("height_cm", models.FloatField(default=0)),
                ("langex_item_id", models.CharField(blank=True, default="", max_length=64)),
                ("source", models.CharField(blank=True, default="langex_api", max_length=32)),
                ("updated_by", models.CharField(blank=True, default="", max_length=64)),
                ("synced_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "oversell_langex_product",
                "ordering": ["local_sku"],
                "indexes": [
                    models.Index(fields=["-synced_at"], name="oversell_la_synced__a1b2c3_idx"),
                    models.Index(fields=["-updated_at"], name="oversell_la_updated__d4e5f6_idx"),
                ],
            },
        ),
    ]
