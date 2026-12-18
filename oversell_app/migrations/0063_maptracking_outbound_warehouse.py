from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("oversell_app", "0062_orderline_summary_indexes"),
    ]

    operations = [
        migrations.AddField(
            model_name="maptracking",
            name="outbound_warehouse",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
