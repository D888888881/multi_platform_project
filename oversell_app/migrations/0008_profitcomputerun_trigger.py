# Generated manually for ProfitComputeRun.trigger

import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0007_runcursor_value_text"),
    ]

    operations = [
        migrations.AddField(
            model_name="profitcomputerun",
            name="trigger",
            field=models.CharField(
                choices=[("portal", "门户手动计算"), ("realtime", "实时/定时")],
                db_index=True,
                default="realtime",
                max_length=16,
            ),
        ),
        migrations.AddIndex(
            model_name="profitcomputerun",
            index=models.Index(
                fields=["trigger", "-computed_at"],
                name="oversell_pr_trigger_c0e1a2_idx",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="profitcomputerun",
            name="uniq_shop_profit_run_range",
        ),
        migrations.AddConstraint(
            model_name="profitcomputerun",
            constraint=models.UniqueConstraint(
                fields=("shop_id", "start_date", "end_date", "trigger"),
                name="uniq_shop_profit_run_range_trigger",
            ),
        ),
    ]
