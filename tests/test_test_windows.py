from datetime import date
from uuid import uuid4

from fastapi.testclient import TestClient

from agentquant.api import create_app
from agentquant.contracts import RunSpec
from agentquant.demo import dataset_for, load_dataset
from agentquant.jobs import JobStore
from agentquant.worker import run_once


def spec(**updates):
    return RunSpec(run_id=uuid4(), submission_id=uuid4(), baseline_id="factor-rank",
                   dataset_id="synthetic-year-v1", rules_version="demo-v1", **updates)


def test_calendar_windows_and_official_is_unchanged():
    quick = dataset_for(spec(test_window="quick"))
    full = dataset_for(spec(test_window="full"))
    assert quick.days[0].trading_date == date(2025, 11, 3)
    assert full.days[0].trading_date == date(2025, 1, 1)
    assert quick.days[-1].trading_date == full.days[-1].trading_date == date(2025, 12, 31)
    assert len(quick.days) == 43
    assert len(full.days) == 261
    assert dataset_for(spec(kind="official", test_window="quick")) == full
    assert dataset_for(spec()) == load_dataset("synthetic-year-v1")


def test_mode_is_persisted_idempotent_and_changes_actual_worker_results(tmp_path):
    database = tmp_path / "windows.sqlite3"
    with TestClient(create_app(database)) as client:
        submission = client.post("/api/v1/submissions", json={
            "name": "周期测试", "source": {"kind": "baseline", "baseline_id": "factor-rank"},
        }).raise_for_status().json()
        body = {"submission_id": submission["id"], "dataset_id": "synthetic-year-v1", "test_window": "quick"}
        headers = {"Idempotency-Key": "same-window"}
        quick = client.post("/api/v1/runs", json=body, headers=headers).raise_for_status().json()
        assert quick["test_window"] == "quick"
        assert client.post("/api/v1/runs", json=body, headers=headers).json()["id"] == quick["id"]
        assert client.post("/api/v1/runs", json={**body, "test_window": "full"}, headers=headers).status_code == 409
        full = client.post("/api/v1/runs", json={**body, "test_window": "full"},
                           headers={"Idempotency-Key": "full-window"}).raise_for_status().json()
        assert run_once(JobStore(database))
        assert run_once(JobStore(database))
        for run, count in [(quick, 43), (full, 261)]:
            base = f"/api/v1/runs/{run['id']}"
            result = client.get(base + "/result").raise_for_status().json()
            assert len(result["equity"]) == count
            assert result["accounts"][0]["positions"] == []
            assert result["equity"][0]["equity"] == "100000.00"
            assert all(trade["trading_date"] >= result["equity"][0]["trading_date"] for trade in result["trades"])
            assert len(client.get(base + "/replay").raise_for_status().json()["days"]) == count
            assert client.get(base).json()["test_window"] == run["test_window"]


def test_invalid_window_is_rejected(tmp_path):
    with TestClient(create_app(tmp_path / "jobs.sqlite3")) as client:
        response = client.post("/api/v1/runs", json={"submission_id": str(uuid4()), "dataset_id": "synthetic-v1", "test_window": "ten-years"}, headers={"Idempotency-Key": "bad"})
        assert response.status_code == 422
