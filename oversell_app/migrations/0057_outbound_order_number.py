from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0056_skusellingpricelimit_price_changed_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="maptracking",
            name="outbound_order_no",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
        migrations.AddField(
            model_name="profitorder",
            name="outbound_order_number",
            field=models.CharField(blank=True, default="", max_length=128),
        ),
    ]
