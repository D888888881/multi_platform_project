from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0057_outbound_order_number"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderline",
            name="image_url",
            field=models.CharField(blank=True, default="", max_length=1024),
        ),
    ]
