from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0055_selling_price_limit_logistics"),
    ]

    operations = [
        migrations.AddField(
            model_name="skusellingpricelimit",
            name="price_changed_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddIndex(
            model_name="skusellingpricelimit",
            index=models.Index(
                fields=["-price_changed_at"], name="oversell_sk_price_c_7f2a1b_idx"
            ),
        ),
    ]
