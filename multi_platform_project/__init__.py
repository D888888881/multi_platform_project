import pymysql

pymysql.install_as_MySQLdb()

# 确保 Django 启动时加载 Celery app（@shared_task 绑定）
from .celery import app as celery_app

__all__ = ("celery_app",)
