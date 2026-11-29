from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from agentquant import demo
from agentquant.api import create_app
from agentquant.demo import FactorRankStrategy, RULES, load_dataset
from agentquant.evaluator import Dataset, EvaluationError, evaluate
from agentquant.jobs import JobStore
from agentquant.worker import run_once


def submit(client: TestClient, baseline: str = "factor-rank") -> dict:
    response = client.post("/api/v1/submissions", json={
        "name": "基线",
        "source": {"kind": "baseline", "baseline_id": baseline},
    })
    assert response.status_code == 201
    return response.json()


def test_http_worker_and_result(tmp_path: Path) -> None:
    database = tmp_path / "jobs.sqlite3"
    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as client:
        assert client.get("/api/v1/catalog").json()["datasets"][0]["id"] == "synthetic-v1"
        submission = submit(client)
        headers = {"Idempotency-Key": str(uuid4())}
        body = {"submission_id": submission["id"], "dataset_id": "synthetic-v1"}
        created = client.post("/api/v1/runs", json=body, headers=headers)
        assert created.status_code == 202
        assert created.json()["status"] == "QUEUED"
        assert client.post("/api/v1/runs", json=body, headers=headers).json()["id"] == created.json()["id"]
        other = submit(client, "cash")
        conflict = client.post(
            "/api/v1/runs", json={**body, "submission_id": other["id"]}, headers=headers,
        )
        assert conflict.status_code == 409
        run_url = f"/api/v1/runs/{created.json()['id']}"
        assert client.get(f"{run_url}/result").status_code == 409
        store = JobStore(database)
        assert run_once(store)
        assert not run_once(store)
        assert client.get(run_url).json()["status"] == "SUCCEEDED"
        result = client.get(f"{run_url}/result").json()
        assert [Decimal(point["equity"]) for point in result["equity"]] == [
            Decimal("100000"), Decimal("100489.80"), Decimal("100979.40"), Decimal("101449.32"),
        ]
        assert result["trades"][0]["asset_id"] == "A001"
        assert result["trades"][0]["shares"] == 5000

    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as restarted:
        assert restarted.get(f"{run_url}/result").json() == result


def test_expired_worker_cannot_commit(tmp_path: Path) -> None:
    database = tmp_path / "jobs.sqlite3"
    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as client:
        submission = submit(client)
        response = client.post(
            "/api/v1/runs", headers={"Idempotency-Key": str(uuid4())},
            json={"submission_id": submission["id"], "dataset_id": "synthetic-v1"},
        )
        assert response.status_code == 202
        store = JobStore(database)
        expired = store.claim(lease_seconds=0)
        assert expired is not None
        assert run_once(store)
        result = evaluate(load_dataset("synthetic-v1"), FactorRankStrategy(), RULES)
        assert not store.finish(expired, result)


def test_future_price_changes_cannot_change_prior_trades() -> None:
    dataset = load_dataset("synthetic-v1")
    changed_rows = dataset.model_dump(mode="json")
    changed_rows["days"][3]["market"][0]["open"] = "22.00"
    changed = Dataset.model_validate(changed_rows)
    original = evaluate(dataset, FactorRankStrategy(), RULES)
    modified = evaluate(changed, FactorRankStrategy(), RULES)
    assert original.equity[:-1] == modified.equity[:-1]
    assert original.trades[:-1] == modified.trades[:-1]
    assert original.trades[-1] != modified.trades[-1]


@pytest.mark.parametrize("dataset_id", ["synthetic-v1", "synthetic-execution-v1"])
@pytest.mark.parametrize("baseline", ["cash", "buy-hold", "factor-rank"])
def test_all_baselines_match_direct_evaluation(tmp_path: Path, dataset_id: str, baseline: str) -> None:
    database = tmp_path / "runs.sqlite3"
    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as client:
        submission = submit(client, baseline)
        queued = client.post(
            "/api/v1/runs", headers={"Idempotency-Key": str(uuid4())},
            json={"submission_id": submission["id"], "dataset_id": dataset_id},
        )
        assert queued.status_code == 202
        assert run_once(JobStore(database))
        run_id = queued.json()["id"]
        response = client.get(f"/api/v1/runs/{run_id}/result")
        assert response.status_code == 200
        direct = evaluate(
            load_dataset(dataset_id), demo.BASELINES[baseline](), demo.RULESETS[queued.json()["rules_version"]],
        )
        assert response.json() == direct.model_dump(mode="json")


def test_execution_run_error_is_visible_and_can_be_followed_by_success(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "runs.sqlite3"
    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as client:
        submission = submit(client)
        run_id = client.post(
            "/api/v1/runs", headers={"Idempotency-Key": str(uuid4())},
            json={"submission_id": submission["id"], "dataset_id": "synthetic-execution-v1"},
        ).json()["id"]
        with monkeypatch.context() as context:
            def invalid_data(spec):
                raise EvaluationError("DATA_INVALID", "开盘成交量缺失")

            context.setattr(demo, "run", invalid_data)
            assert run_once(JobStore(database))
        failure = client.get(f"/api/v1/runs/{run_id}").json()
        assert failure["status"] == "FAILED"
        assert failure["error"]["code"] == "DATA_INVALID"
        assert client.get(f"/api/v1/runs/{run_id}/result").status_code == 409
        next_run = client.post(
            "/api/v1/runs", headers={"Idempotency-Key": str(uuid4())},
            json={"submission_id": submission["id"], "dataset_id": "synthetic-execution-v1"},
        ).json()["id"]
        assert run_once(JobStore(database))
        assert client.get(f"/api/v1/runs/{next_run}").json()["status"] == "SUCCEEDED"
