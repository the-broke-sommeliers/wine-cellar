import os

from celery import Celery
from celery.schedules import crontab

from wine_cellar.backup import tasks as backup_tasks  # noqa: F401

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "wine_cellar.conf.settings")

celery_app = Celery(task_cls="wine_cellar.backup.tasks:CoordinatedTask")
celery_app.config_from_object("django.conf:settings", namespace="CELERY")
celery_app.autodiscover_tasks()

celery_app.conf.beat_schedule = {
    "drink_by_reminder": {
        "task": "drink_by_reminder",
        "schedule": crontab(minute="30", hour="2"),
    },
    "opened_bottle_reminder": {
        "task": "opened_bottle_reminder",
        "schedule": crontab(minute="30", hour="2"),
    },
}
