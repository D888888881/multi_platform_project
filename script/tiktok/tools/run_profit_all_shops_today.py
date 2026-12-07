"""全店重算墨西哥业务日毛利（CLI）。"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
TIKTOK = Path(__file__).resolve().parents[1]
for p in (ROOT, TIKTOK):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()


def _mexico_today() -> str:
    return datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()


def main() -> int:
    parser = argparse.ArgumentParser(description="全店毛利：墨西哥业务日")
    parser.add_argument("--date", default="", help="YYYY-MM-DD，默认墨西哥今天")
    parser.add_argument(
        "--celery",
        action="store_true",
        help="创建 ProfitJob 并入队 profit.run_portal_job",
    )
    parser.add_argument("--no-alliance", action="store_true")
    parser.add_argument(
        "--workers",
        type=int,
        default=6,
        help="并发店铺数（直连模式）",
    )
    args = parser.parse_args()

    day = (args.date or _mexico_today()).strip()[:10]
    from oversell_app.models import Shop

    shop_ids = list(
        Shop.objects.filter(platform="tiktok", enabled=True)
        .order_by("shop_id")
        .values_list("shop_id", flat=True)
    )
    if not shop_ids:
        print("[profit] 无启用店铺")
        return 1

    print(f"[profit] 日期={day}（墨西哥） 店铺数={len(shop_ids)}")

    if args.celery:
        from django.core.cache import cache
        from django.utils import timezone
        from oversell_app.models import ProfitJob
        from oversell_app.tasks import PROFIT_LOCK_KEY, profit_run_portal_job

        if cache.get(PROFIT_LOCK_KEY):
            print("[profit] 另有毛利任务占锁，请稍后再试")
            return 2
        active = ProfitJob.objects.filter(
            status__in=ProfitJob.ACTIVE_STATUSES
        ).first()
        if active:
            print(f"[profit] 已有任务 #{active.id} status={active.status}")
            return 2

        job = ProfitJob.objects.create(
            status=ProfitJob.ST_QUEUED,
            start_date=day,
            end_date=day,
            shop_ids=shop_ids,
            total_shops=len(shop_ids),
            message=f"CLI 全店 {day}",
            fetch_alliance=not args.no_alliance,
            force_full_outbound=False,
            created_by="cli",
        )
        async_res = profit_run_portal_job.delay(job.id)
        job.celery_task_id = str(async_res.id or "")
        job.updated_at = timezone.now()
        job.save(update_fields=["celery_task_id", "updated_at"])
        print(f"[profit] 已入队 ProfitJob #{job.id} celery={job.celery_task_id}")
        return 0

    from profit.sync import recompute_many_shops

    result = recompute_many_shops(
        shop_ids,
        day,
        day,
        fetch_alliance=not args.no_alliance,
        use_open_api=False,
        max_workers=max(1, int(args.workers)),
        verbose=True,
        force_full_outbound=False,
        trigger="portal",
    )
    print(
        f"[profit] 完成 written={result.get('written')} "
        f"profit_sum={result.get('profit_sum')} sales_sum={result.get('sales_sum')} "
        f"failed={result.get('failed_shops')}"
    )
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())