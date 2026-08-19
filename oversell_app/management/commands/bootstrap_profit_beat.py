"""注册/修复近 7 日毛利趋势日更 Celery Beat 任务。"""

from __future__ import annotations

import sys
from pathlib import Path

from django.core.management.base import BaseCommand

_TIKTOK_DIR = Path(__file__).resolve().parents[3] / "script" / "tiktok"
if str(_TIKTOK_DIR) not in sys.path:
    sys.path.insert(0, str(_TIKTOK_DIR))


class Command(BaseCommand):
    help = (
        "注册/修复近7日毛利趋势日更任务（profit-daily-trend）。"
        "会纠正错误 UTC crontab，并重置异常调度计数。"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--lookback-days",
            type=int,
            default=7,
            help="补缺回看天数（不含今日），默认 7",
        )
        parser.add_argument(
            "--disable",
            action="store_true",
            help="仅停用任务",
        )

    def handle(self, *args, **options):
        from profit.job_manager import heal_schedule, start_loop, stop_loop

        if options["disable"]:
            result = stop_loop()
            self.stdout.write(self.style.WARNING(result.get("message", "stopped")))
            return

        # heal：纠正时区 + 重置 run 计数，避免启动连环 due
        result = heal_schedule(lookback_days=options["lookback_days"])
        # 再走一遍 start_loop 保证 enabled/kwargs 一致
        start_loop(lookback_days=options["lookback_days"], enable=True)
        self.stdout.write(self.style.SUCCESS(result.get("message", "done")))
        self.stdout.write(
            f"  task={result.get('periodic_task')} "
            f"enabled={result.get('enabled')} "
            f"schedule={result.get('schedule')} "
            f"lookback={result.get('lookback_days')}d "
            f"total_run_count={result.get('total_run_count')}"
        )
        fx = result.get("fx") or {}
        self.stdout.write(
            f"  fx_task={fx.get('periodic_task')} "
            f"enabled={fx.get('enabled')} "
            f"schedule={fx.get('schedule')}"
        )
        self.stdout.write(
            "  今日毛利由防超卖同频更新；本任务每天墨西哥 01:10 只补历史空缺。"
            " 汇率每天墨西哥 00:30 自动刷新。"
        )
