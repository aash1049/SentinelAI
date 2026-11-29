
from celery import Celery
from celery.schedules import crontab

from app.core.config import settings


celery_app = Celery(
    "sentinelai",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=[
        "app.tasks.incident_tasks",
        "app.tasks.monitoring_tasks",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,

    beat_schedule={
        "monitor-application-every-minute": {
            "task": "sentinelai.monitor_application",
            "schedule": 60.0,
        },
    },
)
