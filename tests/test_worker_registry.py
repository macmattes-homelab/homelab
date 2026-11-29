from homelab.worker import get_task_registry
from homelab.worker.async_worker import AsyncWorker, JobStatus


def test_job_has_name_and_created_at():
    def my_func():
        return 42

    worker = AsyncWorker()
    job_id = worker.enqueue(my_func)
    job = worker.get_job(job_id)
    assert job is not None
    assert job.name == "my_func"
    assert job.created_at is not None
    assert job.status == JobStatus.PENDING


def test_list_jobs():
    def my_func():
        return 42

    worker = AsyncWorker()
    first = worker.enqueue(my_func)
    second = worker.enqueue(my_func)
    jobs = worker.list_jobs()
    assert {j.job_id for j in jobs} == {first, second}
    # neueste zuerst
    assert jobs[0].created_at >= jobs[1].created_at


def test_get_job_unknown():
    worker = AsyncWorker()
    assert worker.get_job("nope") is None


def test_get_task_registry_returns_global_worker():
    registry = get_task_registry()
    assert hasattr(registry, "list_jobs")
    assert hasattr(registry, "get_job")
    assert registry is get_task_registry()
