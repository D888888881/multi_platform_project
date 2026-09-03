from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("oversell_app", "0038_stock_snapshot_xinhong_avail"),
    ]

    operations = [
        migrations.CreateModel(
            name="OperatorPerformanceTarget",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("user_id", models.IntegerField(db_index=True)),
                ("period_month", models.CharField(db_index=True, max_length=7)),
                ("target_sales", models.FloatField(default=0)),
                ("target_profit", models.FloatField(default=0)),
                ("target_orders", models.IntegerField(default=0)),
                ("note", models.CharField(blank=True, default="", max_length=255)),
                ("updated_by", models.CharField(blank=True, default="", max_length=64)),
                ("updated_at", models.DateTimeField()),
            ],
            options={
                "db_table": "oversell_operator_performance_target",
            },
        ),
        migrations.AddConstraint(
            model_name="operatorperformancetarget",
            constraint=models.UniqueConstraint(
                fields=("user_id", "period_month"),
                name="uniq_operator_perf_target_month",
            ),
        ),
    ]
