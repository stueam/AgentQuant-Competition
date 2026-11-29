from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from agentquant.api import create_app
from agentquant.demo import load_dataset
from agentquant.jobs import JobStore
from agentquant.worker import run_once


def test_replay_prices_match_evaluated_snapshot_and_reject_changed_data(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "replay.sqlite3"
    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as client:
        seeded = client.post("/api/v1/competition/demo").json()
        response = client.post("/api/v1/competition/evaluate", json={
            "submission_id": seeded["submissions"][0]["id"],
        }, headers={"Idempotency-Key": str(uuid4())}).json()
        run_id = response["run"]["id"]
        assert run_once(JobStore(database))
        dataset = load_dataset(response["run"]["dataset_id"])
        replay = client.get(f"/api/v1/runs/{run_id}/replay").json()
        result = client.get(f"/api/v1/runs/{run_id}/result").json()
        assert [day["trading_date"] for day in replay["days"]] == [point["trading_date"] for point in result["equity"]]
        for original, projected in zip(dataset.days, replay["days"], strict=True):
            assert [quote["asset_id"] for quote in projected["quotes"]] == [row.asset_id for row in original.market]
            for row, quote in zip(original.market, projected["quotes"], strict=True):
                assert quote["open"] == (str(row.open) if row.open is not None else None)
                assert quote["close"] == (str(row.close) if row.close is not None else None)
        changed_data = dataset.model_dump()
        changed_data["days"][0]["market"][0]["close"] += Decimal("0.01")
        changed = type(dataset).model_validate(changed_data)
        monkeypatch.setattr("agentquant.api.load_dataset", lambda _: changed)
        rejected = client.get(f"/api/v1/runs/{run_id}/replay")
        assert rejected.status_code == 409
        assert rejected.json()["code"] == "REPLAY_DATA_MISMATCH"
