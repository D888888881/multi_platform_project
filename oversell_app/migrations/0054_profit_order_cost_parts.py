from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0053_profit_compute_run_portal_job"),
    ]

    operations = [
        migrations.AddField(
            model_name="profitorder",
            name="cost_parts",
            field=models.CharField(blank=True, default="", max_length=512),
        ),
    ]
