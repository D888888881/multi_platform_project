from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0043_stock_snapshot_age_batch_lines"),
    ]

    operations = [
        migrations.AlterField(
            model_name="langexproduct",
            name="source",
            field=models.CharField(blank=True, default="langex_api", max_length=256),
        ),
    ]
