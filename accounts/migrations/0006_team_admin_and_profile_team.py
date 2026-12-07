from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0005_feishu_notify_name"),
    ]

    operations = [
        migrations.AlterField(
            model_name="operatorprofile",
            name="role",
            field=models.CharField(
                choices=[
                    ("super_admin", "超级管理员"),
                    ("team_admin", "团队管理员"),
                    ("operator", "运营"),
                    ("finance", "财务"),
                ],
                db_index=True,
                default="operator",
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="operatorprofile",
            name="team",
            field=models.CharField(
                blank=True,
                db_index=True,
                default="",
                help_text="所属团队：hongge=TikTok团队，liping=多平台团队；团队管理员必填",
                max_length=16,
            ),
        ),
    ]
