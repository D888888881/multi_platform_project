from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0052_pending_replenish_attempt_log"),
    ]

    operations = [
        migrations.AddField(
            model_name="profitcomputerun",
            name="portal_job_id",
            field=models.PositiveIntegerField(blank=True, db_index=True, null=True),
        ),
    ]
