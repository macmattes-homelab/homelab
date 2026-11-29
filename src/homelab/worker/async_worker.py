import logging
import queue
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

_log = logging.getLogger("homelab.worker")


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class Job:
    job_id: str
    func: Callable[..., Any]
    args: tuple = field(default_factory=tuple)
    kwargs: dict = field(default_factory=dict)
    status: JobStatus = JobStatus.PENDING
    result: Any = None
    error: str | None = None
    name: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if not self.name:
            self.name = getattr(self.func, "__name__", str(self.func))


class AsyncWorker:
    def __init__(self, num_workers: int = 1):
        self._queue: queue.Queue[Job | None] = queue.Queue()
        self._workers: list[threading.Thread] = []
        self._num_workers = num_workers
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._running = False

    def start(self):
        if self._running:
            return
        self._running = True
        for _ in range(self._num_workers):
            t = threading.Thread(target=self._worker_loop, daemon=True)
            t.start()
            self._workers.append(t)
        _log.info("AsyncWorker started with %d workers", self._num_workers)

    def stop(self):
        self._running = False
        for _ in self._workers:
            self._queue.put(None)
        for t in self._workers:
            t.join(timeout=5)
        self._workers.clear()
        _log.info("AsyncWorker stopped")

    def enqueue(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
        job_id = str(uuid.uuid4())[:8]
        job = Job(job_id=job_id, func=func, args=args, kwargs=kwargs)
        with self._lock:
            self._jobs[job_id] = job
        self._queue.put(job)
        _log.info("Enqueued job %s: %s", job_id, func.__name__)
        return job_id

    def get_status(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            return None
        return {
            "job_id": job.job_id,
            "status": job.status.value,
            "result": job.result,
            "error": job.error,
        }

    def get_job(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> list[Job]:
        with self._lock:
            jobs = list(self._jobs.values())
        return sorted(jobs, key=lambda j: j.created_at, reverse=True)

    def _worker_loop(self):
        while self._running:
            try:
                job = self._queue.get(timeout=1)
                if job is None:
                    break
                self._run_job(job)
            except queue.Empty:
                continue
            except Exception as e:  # noqa: BLE001  # Worker-Loop darf nicht sterben, Fehler wird geloggt
                _log.error("Worker loop error: %s", e)

    def _run_job(self, job: Job):
        job.status = JobStatus.RUNNING
        _log.info("Running job %s: %s", job.job_id, job.func.__name__)
        try:
            result = job.func(*job.args, **job.kwargs)
            job.result = result
            job.status = JobStatus.DONE
            _log.info("Job %s completed", job.job_id)
        except Exception as e:  # noqa: BLE001  # Job-Fehler wird am Job-Objekt festgehalten
            job.error = str(e)
            job.status = JobStatus.FAILED
            _log.error("Job %s failed: %s", job.job_id, e)


_worker_instance: AsyncWorker | None = None
_instance_lock = threading.Lock()


def get_worker() -> AsyncWorker:
    global _worker_instance
    with _instance_lock:
        if _worker_instance is None:
            _worker_instance = AsyncWorker(num_workers=1)
            _worker_instance.start()
        return _worker_instance


def enqueue_job(func: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
    return get_worker().enqueue(func, *args, **kwargs)


def get_job_status(job_id: str) -> dict | None:
    return get_worker().get_status(job_id)


def get_task_registry() -> AsyncWorker:
    """Globaler Worker als Task-Registry (list_jobs/get_job)."""
    return get_worker()
