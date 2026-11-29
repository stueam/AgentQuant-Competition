from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from agentquant.api import create_app
from agentquant.competition import CompetitionStore
from agentquant.contracts import RunError
from agentquant.demo import run
from agentquant.jobs import JobStore
from agentquant.worker import run_once


def test_full_competition_flow_freezes_parameters_and_publishes_real_results(tmp_path: Path) -> None:
    database = tmp_path / "competition.sqlite3"
    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as client:
        seeded = client.post("/api/v1/competition/demo").json()
        assert len(seeded["teams"]) == len(seeded["submissions"]) == 5
        assert len(client.post("/api/v1/competition/demo").json()["teams"]) == 5
        team = seeded["teams"][0]
        created = client.post("/api/v1/submissions", json={
            "name": "新版配置", "team_id": team["id"],
            "source": {"kind": "baseline", "baseline_id": "factor-rank", "parameters": {
                "factor": "f003", "top_k": 2, "exposure_bps": 6000, "rebalance_days": 4,
            }},
        })
        assert created.status_code == 201
        submission = created.json()
        assert client.put(f"/api/v1/teams/{team['id']}/final-selection", json={"submission_id": submission["id"]}).status_code == 200
        assert client.post("/api/v1/runs", headers={"Idempotency-Key": str(uuid4())}, json={
            "submission_id": submission["id"], "dataset_id": "competition-test-v1",
        }).status_code == 403
        headers = {"Idempotency-Key": str(uuid4())}
        assert client.post("/api/v1/competition/batches", headers=headers).status_code == 409
        assert client.post("/api/v1/competition/finalize").status_code == 200
        response = client.post("/api/v1/competition/batches", headers=headers)
        assert response.status_code == 202
        batch = response.json()["batches"][0]
        assert batch["total"] == 5
        assert client.post("/api/v1/competition/batches", headers=headers).json()["batches"][0]["id"] == batch["id"]
        assert client.post("/api/v1/competition/batches", headers={"Idempotency-Key": str(uuid4())}).status_code == 409
        assert client.post(f"/api/v1/competition/batches/{batch['id']}/publish").status_code == 409
        assert client.post("/api/v1/competition/reopen").status_code == 409
        assert client.put(f"/api/v1/teams/{team['id']}/final-selection", json={"submission_id": submission["id"]}).status_code == 409
        assert client.post("/api/v1/submissions", json=submission | {"id": None}).status_code == 422
        assert client.post("/api/v1/submissions", json={"name": "封存后版本", "team_id": team["id"], "source": submission["source"]}).status_code == 409
        store = JobStore(database)
        for _ in range(5):
            claim = store.claim()
            result = run(claim.spec)
            assert claim.spec.kind == "test"
            assert str(claim.spec.batch_id) == batch["id"]
            if str(claim.spec.submission_id) == submission["id"]:
                assert claim.spec.parameters.factor == "f003"
                assert claim.spec.parameters.exposure_bps == 6000
            assert store.finish(claim, result)
        snapshot = client.get("/api/v1/competition").json()
        assert snapshot["phase"] == "COMPLETED"
        completed = snapshot["batches"][0]
        assert completed["completed"] == 5
        assert [entry["rank"] for entry in completed["entries"]] == [1, 2, 3, 4, 5]
        assert all(len(entry["equity"]) == 20 for entry in completed["entries"])
        published = client.post(f"/api/v1/competition/batches/{batch['id']}/publish").json()
        assert published["phase"] == "PUBLISHED"
        frozen_results = published["batches"][0]["entries"]
        assert client.post("/api/v1/competition/reopen").json()["phase"] == "OPEN"
        debug_snapshot = client.get("/api/v1/competition").json()
        assert not debug_snapshot["allowed_actions"]["leaderboard"]
        assert debug_snapshot["batches"][0]["entries"] == []
        final_snapshot = client.put("/api/v1/competition/mode", json={"mode": "final"}).json()
        assert final_snapshot["allowed_actions"]["leaderboard"]
        assert final_snapshot["batches"][0]["entries"] == frozen_results
    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as client:
        assert client.get("/api/v1/competition").json()["batches"][0]["published_at"]


def test_team_ownership_missing_selection_and_name_conflict(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "competition.sqlite3"), headers={"X-Demo-Role": "organizer"}) as client:
        first = client.post("/api/v1/teams", json={"name": "甲队"}).json()
        second = client.post("/api/v1/teams", json={"name": "乙队"}).json()
        assert client.post("/api/v1/teams", json={"name": "甲队"}).status_code == 409
        assert client.post("/api/v1/submissions", json={
            "name": "不存在队伍", "team_id": str(uuid4()), "source": {"kind": "baseline", "baseline_id": "cash"},
        }).status_code == 404
        submission = client.post("/api/v1/submissions", json={
            "name": "甲队策略", "team_id": first["id"], "source": {"kind": "baseline", "baseline_id": "cash"},
        }).json()
        assert client.put(f"/api/v1/teams/{second['id']}/final-selection", json={"submission_id": submission["id"]}).status_code == 404
        assert client.post("/api/v1/competition/batches", headers={"Idempotency-Key": str(uuid4())}).status_code == 409


def test_failed_team_has_no_rank_and_batch_can_publish(tmp_path: Path) -> None:
    database = tmp_path / "competition.sqlite3"
    with TestClient(create_app(database), headers={"X-Demo-Role": "organizer"}) as client:
        client.post("/api/v1/competition/demo")
        client.post("/api/v1/competition/finalize")
        batch = client.post("/api/v1/competition/batches", headers={"Idempotency-Key": str(uuid4())}).json()["batches"][0]
        store = JobStore(database)
        claim = store.claim()
        assert store.finish(claim, RunError(code="STRATEGY_ERROR", message="策略执行失败"))
        while run_once(store):
            pass
        published = client.post(f"/api/v1/competition/batches/{batch['id']}/publish").json()["batches"][0]
        assert published["failed"] == 1
        assert published["completed"] == 4
        assert published["entries"][-1]["rank"] is None
        assert published["entries"][-1]["metrics"] is None


def test_concurrent_batch_creation_with_same_key_creates_one_batch(tmp_path: Path) -> None:
    jobs = JobStore(tmp_path / "competition.sqlite3")
    service = CompetitionStore(jobs)
    service.seed()
    service.enter_final()
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: service.start_batch(key), range(2)))
    assert ids[0] == ids[1]
    assert len(service.snapshot().batches) == 1
    assert len(service.snapshot().batches[0].entries) == 5
