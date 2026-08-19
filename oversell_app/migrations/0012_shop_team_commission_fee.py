# Generated manually for Shop team / commission / account fee / registered_at

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0011_purchase_headway_cost"),
    ]

    operations = [
        migrations.AddField(
            model_name="shop",
            name="team",
            field=models.CharField(
                blank=True,
                choices=[("hongge", "红哥团队"), ("liping", "李平团队")],
                db_index=True,
                default="",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="shop",
            name="shop_commission_rate",
            field=models.FloatField(default=0.06),
        ),
        migrations.AddField(
            model_name="shop",
            name="need_account_fee",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="shop",
            name="account_fee_cny",
            field=models.FloatField(default=0),
        ),
        migrations.AddField(
            model_name="shop",
            name="registered_at",
            field=models.DateField(blank=True, null=True),
        ),
    ]
