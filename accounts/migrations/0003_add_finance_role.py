from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0002_shop_assignment_multi_shop"),
    ]

    operations = [
        migrations.AlterField(
            model_name="operatorprofile",
            name="role",
            field=models.CharField(
                choices=[
                    ("super_admin", "超级管理员"),
                    ("operator", "运营"),
                    ("finance", "财务"),
                ],
                db_index=True,
                default="operator",
                max_length=32,
            ),
        ),
        migrations.AlterField(
            model_name="operatorprofile",
            name="operator_type",
            field=models.CharField(
                choices=[
                    ("shop_ops", "店铺运营"),
                    ("affiliate_ops", "达人运营"),
                    ("ads_ops", "投放运营"),
                    ("general", "综合运营"),
                    ("finance", "财务"),
                ],
                db_index=True,
                default="general",
                max_length=32,
            ),
        ),
    ]
