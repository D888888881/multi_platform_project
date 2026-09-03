"""验证四队列 Celery 配置（Windows / Linux 均可运行）。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

import django

django.setup()

import oversell_app.tasks  # noqa: F401 — 确保任务已注册

from django.conf import settings
from multi_platform_project.celery import app
from multi_platform_project.celery_queues import (
    ALL_QUEUES,
    BEAT_TASK_QUEUE,
    CELERY_TASK_ROUTES,
    queue_for_celery_task,
)


def check_settings() -> list[str]:
    errors: list[str] = []
    queue_names = {q.name for q in settings.CELERY_TASK_QUEUES}
    for q in ALL_QUEUES:
        if q not in queue_names:
            errors.append(f"CELERY_TASK_QUEUES 缺少 {q}")
    for task, route in CELERY_TASK_ROUTES.items():
        expected = route.get("queue")
        if expected not in queue_names:
            errors.append(f"路由 {task} → {expected} 不在已声明队列中")
    return errors


def routed_queue(task_name: str) -> str | None:
    default_q = getattr(settings, "CELERY_TASK_DEFAULT_QUEUE", None) or "celery"
    route = app.amqp.router.route(
        {"task": task_name, "args": [], "kwargs": {}},
        default_q,
    )
    if not route:
        return None
    return route.get("queue")


def check_routes() -> list[str]:
    errors: list[str] = []
    for task_name, route in CELERY_TASK_ROUTES.items():
        expected = route.get("queue")
        actual = routed_queue(task_name)
        if actual != expected:
            errors.append(f"路由不符 {task_name}: 期望 {expected} 实际 {actual}")
        if task_name not in app.tasks:
            errors.append(f"任务未注册: {task_name}")
    return errors


def check_beat() -> list[str]:
    from django_celery_beat.models import PeriodicTask

    errors: list[str] = []
    for pt in PeriodicTask.objects.exclude(task="celery.backend_cleanup"):
        expected = BEAT_TASK_QUEUE.get(pt.task) or queue_for_celery_task(pt.task)
        if not expected:
            continue
        if (pt.queue or "") != expected:
            errors.append(
                f"Beat {pt.name}: queue={pt.queue or '(default)'} 期望 {expected}"
            )
    return errors


def inspect_workers(timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    ping: dict = {}
    while time.time() < deadline:
        try:
            ping = app.control.inspect(timeout=2.0).ping() or {}
        except Exception:
            ping = {}
        if ping:
            break
        time.sleep(0.5)
    active_queues = app.control.inspect(timeout=2.0).active_queues() or {}
    return {"ping": ping, "active_queues": active_queues}


def check_worker_queues(inspect_data: dict) -> list[str]:
    errors: list[str] = []
    ping = inspect_data.get("ping") or {}
    active = inspect_data.get("active_queues") or {}
    if not ping:
        errors.append("无 Worker 响应 ping（请先启动 start_celery.ps1）")
        return errors

    loop_workers = []
    portal_workers = []
    for worker, queues in active.items():
        names = {q.get("name") for q in (queues or [])}
        if names == {"oversell.loop"}:
            loop_workers.append(worker)
        elif names >= {"oversell.profit", "oversell.heavy", "oversell.light"}:
            portal_workers.append(worker)

    if not loop_workers:
        errors.append(f"未找到仅监听 oversell.loop 的 Worker，active_queues={active}")
    if not portal_workers:
        errors.append(
            f"未找到监听 profit+heavy+light 的 Worker，active_queues={active}"
        )
    return errors


def main() -> int:
    sections: list[tuple[str, list[str]]] = [
        ("settings", check_settings()),
        ("routes", check_routes()),
        ("beat", check_beat()),
    ]
    failed = False
    for title, errs in sections:
        if errs:
            failed = True
            print(f"[FAIL] {title}")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"[OK] {title}")

    print("\n--- Worker inspect ---")
    data = inspect_workers()
    print("ping:", list((data.get("ping") or {}).keys()) or "(none)")
    for worker, queues in (data.get("active_queues") or {}).items():
        names = [q.get("name") for q in (queues or [])]
        print(f"  {worker}: {names}")

    w_errs = check_worker_queues(data)
    if w_errs:
        failed = True
        print("[FAIL] workers")
        for e in w_errs:
            print(f"  - {e}")
    else:
        print("[OK] workers")

    if failed:
        print("\n验证未通过")
        return 1
    print("\n全部验证通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
