import os

from celery import Celery

celery_app = Celery("triage", broker=os.getenv("REDIS_URL", "redis://localhost:6379/0"), include=["app.tasks"])
celery_app.conf.update(
    task_default_queue="default",
    task_routes={"tickets.process": {"queue": "llm"}},   # долгие вызовы LLM не мешают остальным задачам
    task_acks_late=True,                 # подтверждаем задачу после выполнения: упал воркер -> задача вернётся
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,        # не копим про запас длинные задачи в одном воркере
    task_ignore_result=True,             # статус живёт в Postgres, result backend не нужен
    # для acks_late на Redis: через это время неподтверждённая задача уйдёт другому воркеру.
    # Должно быть больше самой долгой задачи (ретраи ждут в ETA, но не дольше backoff_max).
    broker_transport_options={"visibility_timeout": 900},
    broker_connection_retry_on_startup=True,
    timezone="UTC",
)
