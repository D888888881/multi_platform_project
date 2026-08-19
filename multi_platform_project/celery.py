import os

from celery import Celery

# Django settings
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "multi_platform_project.settings")

app = Celery("multi_platform_project")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
