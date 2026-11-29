
from homelab.connect.woodpecker.client import WoodpeckerClient
from homelab.worker.async_worker import (
    AsyncWorker,
    JobStatus,
    enqueue_job,
    get_job_status,
)


def dummy_task(x: int, y: int) -> int:
    return x + y


class TestAsyncWorker:
    def test_enqueue_returns_job_id(self):
        worker = AsyncWorker(num_workers=1)
        worker.start()
        try:
            job_id = worker.enqueue(dummy_task, 2, 3)
            assert job_id is not None
            assert len(job_id) == 8
        finally:
            worker.stop()

    def test_get_status_pending(self):
        worker = AsyncWorker(num_workers=1)
        worker.start()
        try:
            job_id = worker.enqueue(dummy_task, 1, 2)
            status = worker.get_status(job_id)
            assert status is not None
            assert status["job_id"] == job_id
            assert status["status"] == JobStatus.PENDING.value
        finally:
            worker.stop()

    def test_job_completes(self):
        worker = AsyncWorker(num_workers=1)
        worker.start()
        try:
            job_id = worker.enqueue(dummy_task, 3, 4)
            import time
            for _ in range(50):
                status = worker.get_status(job_id)
                if status and status["status"] == JobStatus.DONE.value:
                    break
                time.sleep(0.1)
            status = worker.get_status(job_id)
            assert status is not None
            assert status["status"] == JobStatus.DONE.value
            assert status["result"] == 7
        finally:
            worker.stop()

    def test_get_status_unknown_job(self):
        worker = AsyncWorker(num_workers=1)
        worker.start()
        try:
            status = worker.get_status("unknown-id")
            assert status is None
        finally:
            worker.stop()


class TestEnqueueJob:
    def test_enqueue_job_function(self):
        job_id = enqueue_job(dummy_task, 10, 20)
        assert job_id is not None
        import time
        for _ in range(50):
            status = get_job_status(job_id)
            if status and status["status"] == JobStatus.DONE.value:
                break
            time.sleep(0.1)
        status = get_job_status(job_id)
        assert status is not None
        assert status["status"] == JobStatus.DONE.value
        assert status["result"] == 30


class MockResponse:
    def __init__(self, json_data, status_code=200):
        self._json_data = json_data
        self.status_code = status_code

    def raise_for_status(self):
        pass

    def json(self):
        return self._json_data


class TestWoodpeckerClient:
    def test_client_init_with_args(self):
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        assert client.url == "http://localhost:8080"
        assert client.api_key == "test-key"

    def test_toggle_repo_enabled(self, monkeypatch):
        called = {}

        def mock_request(method, url, **kwargs):
            called["method"] = method
            called["url"] = url
            return MockResponse({"id": "repo1", "enabled": True})

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        result = client.toggle_repo("repo1", enabled=True)
        assert called["method"] == "POST"
        assert "/repos/repo1/enable" in called["url"]
        assert result["enabled"] is True

    def test_toggle_repo_disabled(self, monkeypatch):
        called = {}

        def mock_request(method, url, **kwargs):
            called["method"] = method
            called["url"] = url
            return MockResponse({"id": "repo1", "enabled": False})

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        result = client.toggle_repo("repo1", enabled=False)
        assert called["method"] == "POST"
        assert "/repos/repo1/disable" in called["url"]
        assert result["enabled"] is False

    def test_list_pipelines(self, monkeypatch):
        called = {}

        def mock_request(method, url, **kwargs):
            called["method"] = method
            called["url"] = url
            called["params"] = kwargs.get("params")
            return MockResponse([
                {"number": 1, "status": "success", "branch": "main"},
                {"number": 2, "status": "failure", "branch": "main"},
            ])

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        result = client.list_pipelines("repo1", branch="main", per_page=5)
        assert called["method"] == "GET"
        assert "/repos/repo1/pipelines" in called["url"]
        assert called["params"] == {"page": 1, "per_page": 5, "branch": "main"}
        assert len(result) == 2

    def test_list_pipelines_no_branch(self, monkeypatch):
        called = {}

        def mock_request(method, url, **kwargs):
            called["params"] = kwargs.get("params")
            return MockResponse([])

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        client.list_pipelines("repo1")
        assert called["params"] == {"page": 1, "per_page": 25}

    def test_get_pipeline(self, monkeypatch):
        called = {}

        def mock_request(method, url, **kwargs):
            called["method"] = method
            called["url"] = url
            return MockResponse({"number": 42, "status": "failure"})

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        result = client.get_pipeline("repo1", 42)
        assert called["method"] == "GET"
        assert "/repos/repo1/pipelines/42" in called["url"]
        assert result["number"] == 42

    def test_get_step_logs_list(self, monkeypatch):
        called = {}

        def mock_request(method, url, **kwargs):
            called["url"] = url
            return MockResponse([
                {"out": "line1\n"},
                {"out": "line2\n"},
            ])

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        result = client.get_step_logs("repo1", 42, 3)
        assert "/repos/repo1/pipelines/42/logs/3" in called["url"]
        assert result == "line1\nline2\n"

    def test_get_step_logs_string(self, monkeypatch):
        def mock_request(method, url, **kwargs):
            return MockResponse("raw log output")

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        result = client.get_step_logs("repo1", 42, 3)
        assert result == "raw log output"

    def test_restart_pipeline_success(self, monkeypatch):
        called = {}

        def mock_request(method, url, **kwargs):
            called["method"] = method
            called["url"] = url
            return MockResponse({}, status_code=204)

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        ok = client.restart_pipeline("repo1", 42)
        assert ok is True
        assert called["method"] == "POST"
        assert "/repos/repo1/pipelines/42" in called["url"]

    def test_restart_pipeline_failure(self, monkeypatch):
        def mock_request(method, url, **kwargs):
            resp = MockResponse({}, status_code=404)
            return resp

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        ok = client.restart_pipeline("repo1", 42)
        assert ok is False

    def test_get_latest_pipeline(self, monkeypatch):
        def mock_request(method, url, **kwargs):
            return MockResponse([
                {"number": 5, "status": "success", "branch": "main"},
            ])

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        latest = client.get_latest_pipeline("repo1")
        assert latest is not None
        assert latest["number"] == 5

    def test_get_latest_pipeline_empty(self, monkeypatch):
        def mock_request(method, url, **kwargs):
            return MockResponse([])

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        latest = client.get_latest_pipeline("repo1")
        assert latest is None

    def test_get_failed_step_logs(self, monkeypatch):
        call_log = []

        def mock_request(method, url, **kwargs):
            call_log.append((method, url))
            if "logs" in url:
                return MockResponse([{"out": "error: connection refused\n"}])
            if "pipelines" in url and "logs" not in url:
                return MockResponse({
                    "workflows": [{
                        "children": [
                            {"name": "build", "state": "failure", "pid": 1},
                            {"name": "test", "state": "success", "pid": 2},
                        ]
                    }]
                })
            return MockResponse({})

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        failed = client.get_failed_step_logs("repo1", 42)
        assert len(failed) == 1
        assert failed[0]["name"] == "build"
        assert "connection refused" in failed[0]["logs"]

    def test_get_failed_step_logs_no_failures(self, monkeypatch):
        def mock_request(method, url, **kwargs):
            return MockResponse({
                "workflows": [{
                    "children": [
                        {"name": "build", "state": "success", "pid": 1},
                    ]
                }]
            })

        monkeypatch.setattr("requests.request", mock_request)
        client = WoodpeckerClient(url="http://localhost:8080", api_key="test-key")
        failed = client.get_failed_step_logs("repo1", 42)
        assert failed == []
