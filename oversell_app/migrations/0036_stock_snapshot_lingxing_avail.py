from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0035_project_group_refund_rate"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="lingxing_avail",
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
