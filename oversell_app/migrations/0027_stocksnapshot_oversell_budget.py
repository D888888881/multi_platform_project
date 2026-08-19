from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0026_bulkzerolinksjob"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="oversell_budget",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="stocksnapshot",
            name="oversell_budget_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
