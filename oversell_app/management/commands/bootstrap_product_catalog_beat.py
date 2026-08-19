"""注册/停用 TikTok Product 全量+增量拉品 Beat 任务。"""

from __future__ import annotations

import sys
from pathlib import Path

from django.core.management.base import BaseCommand

_TIKTOK_DIR = Path(__file__).resolve().parents[3] / "script" / "tiktok"
if str(_TIKTOK_DIR) not in sys.path:
    sys.path.insert(0, str(_TIKTOK_DIR))


class Command(BaseCommand):
    help = (
        "注册 Product 拉品定时任务："
        "全量（默认每周日北京时间 00:00，可在防超卖配置调整）+ "
        "增量（每天 0/6/12/18:40 北京时间）。"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--disable",
            action="store_true",
            help="停用全量/增量任务",
        )
        parser.add_argument(
            "--status",
            action="store_true",
            help="仅查看状态",
        )

    def handle(self, *args, **options):
        from oversell.catalog_job import start_schedules, status_snapshot, stop_schedules

        if options["status"]:
            snap = status_snapshot()
            self.stdout.write(self.style.SUCCESS(str(snap)))
            return

        if options["disable"]:
            result = stop_schedules()
            self.stdout.write(self.style.WARNING(result.get("message", "stopped")))
            return

        result = start_schedules(enable=True)
        # 若 DB 已有防超卖配置，用配置覆盖默认 cron
        try:
            from oversell.catalog_job import apply_schedule_from_config

            apply_schedule_from_config()
        except Exception:
            pass
        full = result.get("full") or {}
        incr = result.get("incremental") or {}
        self.stdout.write(self.style.SUCCESS(result.get("message", "done")))
        self.stdout.write(
            f"  full={full.get('periodic_task')} enabled={full.get('enabled')} "
            f"schedule={full.get('schedule')}"
        )
        self.stdout.write(
            f"  incr={incr.get('periodic_task')} enabled={incr.get('enabled')} "
            f"schedule={incr.get('schedule')}"
        )
        self.stdout.write(
            "  手动跑一轮: cd script/tiktok && python -m oversell.product_catalog full"
        )
