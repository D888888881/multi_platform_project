from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0016_fix_ordered_local_sku_default"),
    ]

    operations = [
        migrations.CreateModel(
            name="FeishuDirectoryCache",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        default=1, primary_key=True, serialize=False
                    ),
                ),
                (
                    "users",
                    models.JSONField(
                        blank=True,
                        default=list,
                        help_text="[{name, open_id, user_id}, ...]",
                    ),
                ),
                ("user_count", models.PositiveIntegerField(default=0)),
                ("scope_dept_count", models.PositiveIntegerField(default=0)),
                (
                    "last_error",
                    models.CharField(blank=True, default="", max_length=512),
                ),
                ("synced_at", models.DateTimeField(blank=True, null=True)),
                (
                    "updated_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
            ],
            options={
                "db_table": "oversell_feishu_directory_cache",
            },
        ),
    ]
