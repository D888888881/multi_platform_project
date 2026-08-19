from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0003_add_finance_role"),
    ]

    operations = [
        migrations.AddField(
            model_name="operatorprofile",
            name="feishu_receive_ids",
            field=models.TextField(
                blank=True,
                default="",
                help_text="飞书接收人 ID，多个用逗号或换行分隔",
            ),
        ),
        migrations.AddField(
            model_name="operatorprofile",
            name="feishu_receive_id_type",
            field=models.CharField(
                blank=True,
                default="open_id",
                help_text="open_id / user_id / email",
                max_length=16,
            ),
        ),
    ]
