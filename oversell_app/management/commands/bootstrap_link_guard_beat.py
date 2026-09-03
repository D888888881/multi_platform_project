"""注册 link_guard 定期扫描 Beat 任务（目录 seller 与 local_sku 不一致）。"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "注册/停用 oversell.scan_listing_seller_mismatch 定时任务（默认每周一 04:10）。"

    def add_arguments(self, parser):
        parser.add_argument("--disable", action="store_true", help="停用任务")
        parser.add_argument("--status", action="store_true", help="查看状态")

    def handle(self, *args, **options):
        from django_celery_beat.models import CrontabSchedule, PeriodicTask, PeriodicTasks

        from multi_platform_project.celery_queues import QUEUE_LIGHT

        task_name = "oversell.link_guard.catalog_mismatch_scan"
        celery_task = "oversell.scan_listing_seller_mismatch"

        if options["status"]:
            t = PeriodicTask.objects.filter(name=task_name).first()
            if not t:
                self.stdout.write("未注册")
                return
            self.stdout.write(
                f"name={t.name} enabled={t.enabled} task={t.task} "
                f"kwargs={t.kwargs}"
            )
            return

        if options["disable"]:
            n = PeriodicTask.objects.filter(name=task_name).update(enabled=False)
            PeriodicTasks.update_changed()
            self.stdout.write(self.style.WARNING(f"已停用 {n} 个任务"))
            return

        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute="10",
            hour="4",
            day_of_week="1",
            day_of_month="*",
            month_of_year="*",
            timezone="America/Mexico_City",
        )
        task, created = PeriodicTask.objects.update_or_create(
            name=task_name,
            defaults={
                "task": celery_task,
                "queue": QUEUE_LIGHT,
                "crontab": schedule,
                "kwargs": json.dumps({"limit": 3000}),
                "enabled": True,
            },
        )
        PeriodicTasks.update_changed()
        verb = "创建" if created else "更新"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} Beat：{task.name} → {celery_task} "
                f"(周一 04:10 MX，limit=3000)"
            )
        )
