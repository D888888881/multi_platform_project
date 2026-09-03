"""将 django-celery-beat PeriodicTask 的 queue 字段对齐到四队列方案。"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django_celery_beat.models import PeriodicTask, PeriodicTasks

from multi_platform_project.celery_queues import BEAT_TASK_QUEUE, queue_for_celery_task


class Command(BaseCommand):
    help = "修复 Beat 定时任务的 queue 路由（oversell.loop / profit / heavy / light）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--status",
            action="store_true",
            help="仅列出 PeriodicTask 与当前 queue",
        )

    def handle(self, *args, **options):
        if options["status"]:
            for t in PeriodicTask.objects.order_by("name"):
                expected = BEAT_TASK_QUEUE.get(t.task) or queue_for_celery_task(t.task)
                self.stdout.write(
                    f"{t.name} task={t.task} enabled={t.enabled} "
                    f"queue={t.queue or '(default)'} expected={expected or '-'}"
                )
            return

        updated = 0
        for t in PeriodicTask.objects.all():
            expected = BEAT_TASK_QUEUE.get(t.task) or queue_for_celery_task(t.task)
            if not expected:
                continue
            if (t.queue or "") != expected:
                PeriodicTask.objects.filter(pk=t.pk).update(queue=expected)
                updated += 1
                self.stdout.write(f"  {t.name} → queue={expected}")

        if updated:
            PeriodicTasks.update_changed()
        self.stdout.write(
            self.style.SUCCESS(f"已对齐 {updated} 个 Beat 任务的 queue 字段")
        )
