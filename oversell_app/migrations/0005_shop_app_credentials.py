from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0004_portalmessage"),
    ]

    operations = [
        migrations.AddField(
            model_name="shop",
            name="app_key",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="shop",
            name="app_secret",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
    ]
