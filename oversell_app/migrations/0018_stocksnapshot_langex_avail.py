from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0017_feishu_directory_cache"),
    ]

    operations = [
        migrations.AddField(
            model_name="stocksnapshot",
            name="langex_avail",
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
