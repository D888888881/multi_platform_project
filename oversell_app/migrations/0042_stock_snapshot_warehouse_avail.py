from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0041_stock_age_mysql_defaults"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="warehouse_avail",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
