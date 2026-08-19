from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0004_operator_feishu_receive"),
    ]

    operations = [
        migrations.AddField(
            model_name="operatorprofile",
            name="feishu_notify_name",
            field=models.CharField(
                blank=True,
                default="",
                help_text="飞书员工姓名（个人中心可改，默认等于用户名）",
                max_length=64,
            ),
        ),
    ]
