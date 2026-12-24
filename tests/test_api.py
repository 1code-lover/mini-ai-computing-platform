from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app


def test_rest_api_full_lifecycle_and_filters(client: TestClient):
    health = client.get("/healthz")
    assert health.status_code == 200 and health.json()["status"] == "ok"
    assert client.get("/api/v1/health").json()["database"] == "connected"

    bad = client.post("/api/v1/tasks", json={"name": "   ", "gpu_count": 1})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    too_big = client.post("/api/v1/tasks", json={"name": "too-big", "gpu_count": 8})
    assert too_big.status_code == 422
    assert too_big.json()["error"]["code"] == "GPU_COUNT_EXCEEDS_NODE_CAPACITY"

    headers = {"Idempotency-Key": "web-submit-1"}
    r1 = client.post(
        "/api/v1/tasks",
        json={"name": "sft-llama", "gpu_count": 4, "auto_complete": False, "command": "torchrun train.py"},
        headers=headers,
    )
    assert r1.status_code == 201
    task = r1.json()
    assert task["status"] == "RUNNING" and task["node_name"] == "node-a"

    duplicate = client.post(
        "/api/v1/tasks",
        json={"name": "sft-llama", "gpu_count": 4, "auto_complete": False, "command": "torchrun train.py"},
        headers=headers,
    )
    assert duplicate.status_code == 200 and duplicate.json()["id"] == task["id"]

    queued = client.post("/api/v1/tasks", json={"name": "eval-small", "gpu_count": 3}).json()
    assert queued["status"] == "QUEUED"

    page = client.get("/api/v1/tasks", params={"status": "QUEUED", "limit": 10}).json()
    assert page["total"] == 1 and page["items"][0]["id"] == queued["id"]
    search = client.get("/api/v1/tasks", params={"q": "llama"}).json()
    assert search["total"] == 1

    completed = client.post(
        f"/api/v1/tasks/{task['id']}/complete",
        json={"expected_version": task["version"]},
    )
    assert completed.status_code == 200 and completed.json()["status"] == "COMPLETED"

    refreshed_queued = client.get(f"/api/v1/tasks/{queued['id']}").json()
    assert refreshed_queued["status"] == "RUNNING"
    canceled = client.post(
        f"/api/v1/tasks/{queued['id']}/cancel",
        json={"reason": "手动停止", "expected_version": refreshed_queued["version"]},
    )
    assert canceled.status_code == 200 and canceled.json()["status"] == "CANCELED"

    detail_events = client.get(f"/api/v1/tasks/{queued['id']}/events").json()["items"]
    global_events = client.get("/api/v1/events", params={"limit": 20}).json()["items"]
    assert len(global_events) >= len(detail_events)
    event_types = [event["event_type"] for event in detail_events]
    assert event_types[0] == "TASK_CANCELED"
    assert "TASK_SCHEDULED" in event_types and "TASK_SUBMITTED" in event_types

    cluster = client.get("/api/v1/cluster").json()
    assert cluster["summary"]["allocated_gpus"] == 0
    assert cluster["summary"]["completed_tasks"] == 1
    assert cluster["summary"]["canceled_tasks"] == 1

    assert client.get("/api/v1/tasks/does-not-exist").status_code == 404
    assert client.get("/api/v1/not-a-route").status_code == 404
    assert client.get("/docs").status_code == 200


def test_cluster_policy_and_node_cordon_endpoints(client: TestClient):
    policy = client.patch("/api/v1/cluster/policy", json={"policy": "STRICT_FIFO"})
    assert policy.status_code == 200 and policy.json()["policy"] == "STRICT_FIFO"
    invalid = client.patch("/api/v1/cluster/policy", json={"policy": "RANDOM"})
    assert invalid.status_code == 422

    node = client.patch("/api/v1/nodes/node-a", json={"cordoned": True})
    assert node.status_code == 200
    node_a = next(n for n in node.json()["nodes"] if n["name"] == "node-a")
    assert node_a["cordoned"] is True and node_a["available_gpus"] == 0
    assert client.patch("/api/v1/nodes/missing", json={"cordoned": True}).status_code == 404


def test_spa_static_files_and_fallback(tmp_path: Path, recording_executor):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><body>MiniCompute SPA</body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    app = create_app(Settings(database_path=str(tmp_path / "spa.db"), static_dir=dist), recording_executor)
    with TestClient(app) as client:
        assert "MiniCompute SPA" in client.get("/").text
        assert "MiniCompute SPA" in client.get("/jobs/some-deep-link").text
        assert client.get("/assets/app.js").text == "console.log('ok')"
        assert client.get("/api/v1/missing").status_code == 404
