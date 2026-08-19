from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0019_profitjob"),
    ]

    operations = [
        migrations.AddField(
            model_name="profitorder",
            name="last_mile_extra_fee",
            field=models.FloatField(default=0),
        ),
        migrations.AddField(
            model_name="profitformulaconfig",
            name="last_mile_extra_mxn",
            field=models.FloatField(default=8.0),
        ),
        migrations.AddField(
            model_name="profitformulaconfig",
            name="exchange_rate_updated_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="profitformulaconfig",
            name="exchange_rate_source",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
