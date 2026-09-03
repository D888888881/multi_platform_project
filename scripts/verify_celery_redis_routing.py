"""投递任务后检查 Redis 各队列深度（需先停掉对应 Worker）。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

from redis import Redis

from multi_platform_project.celery import app
from multi_platform_project.celery_queues import ALL_QUEUES


def qlen(r: Redis, q: str) -> int:
    return int(r.llen(q))


def main() -> int:
    r = Redis(host="127.0.0.1", port=6379, db=0)
    before = {q: qlen(r, q) for q in ALL_QUEUES}
    loop_res = app.send_task("oversell.run_once")
    profit_res = app.send_task("profit.run_portal_job", args=[-1])
    heavy_res = app.send_task("oversell.run_pending_add_inv_scan_job", args=[-1])
    time.sleep(0.8)
    after = {q: qlen(r, q) for q in ALL_QUEUES}

    print("before", before)
    print("after", after)
    ok = True
    for q, sent in (
        ("oversell.loop", loop_res),
        ("oversell.profit", profit_res),
        ("oversell.heavy", heavy_res),
    ):
        delta = after[q] - before[q]
        print(f"{q} delta={delta} task_id={sent.id}")
        if delta < 1:
            ok = False
            print(f"  FAIL: expected message in {q}")

    for res in (loop_res, profit_res, heavy_res):
        res.revoke(terminate=True)
    for q in ALL_QUEUES:
        while qlen(r, q) > before[q]:
            r.lpop(q)
    print("purged test messages")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
