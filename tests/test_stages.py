import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from agentquant.api import create_app
from agentquant.competition import CompetitionStore
from agentquant.demo_catalog import TRAINING_DATASET_ID
from agentquant.jobs import JobStore
from agentquant.worker import run_once

ORGANIZER = {"X-Demo-Role": "organizer"}


def test_unified_entry_debug_trace_final_publish_and_role_visibility(tmp_path: Path) -> None:
    database = tmp_path / "stages.sqlite3"
    with TestClient(create_app(database), headers=ORGANIZER) as admin:
        seeded = admin.post("/api/v1/competition/demo").json()
        team = seeded["teams"][0]
        other = seeded["teams"][1]
        submission = next(item for item in seeded["submissions"] if item["team_id"] == team["id"])
        access = admin.post('/api/v1/demo/player-access', json={"team_id": team["id"]}).json()
        player_headers = {"X-Demo-Access": access["token"]}
        with TestClient(create_app(database), headers=player_headers) as player:
            snapshot = player.get("/api/v1/competition").json()
            assert snapshot["stage"] == "DEBUG"
            assert snapshot["allowed_actions"]["debug"]
            assert all(item["team_id"] == team["id"] for item in snapshot["submissions"])
            assert [item["id"] for item in snapshot["teams"]] == [team["id"]]
            assert player.post("/api/v1/competition/finalize").status_code == 403
            assert player.put("/api/v1/competition/schedule", json=seeded["schedule"]).status_code == 403
            assert player.post("/api/v1/competition/reopen").status_code == 403
            assert player.post("/api/v1/competition/batches", headers={"Idempotency-Key": str(uuid4())}).status_code == 403
            assert player.post("/api/v1/submissions", json={
                "name": "越权策略", "team_id": other["id"], "source": submission["source"],
            }).status_code == 403
            request_headers = {"Idempotency-Key": str(uuid4())}
            body = {"submission_id": submission["id"]}
            debug_response = player.post("/api/v1/competition/evaluate", headers=request_headers, json=body)
            assert debug_response.status_code == 202
            debug = debug_response.json()
            assert debug["kind"] == "debug"
            assert debug["run"]["dataset_id"] == TRAINING_DATASET_ID
            run_id = debug["run"]["id"]
            assert player.get(f"/api/v1/runs/{run_id}/replay").status_code == 409
            assert player.post("/api/v1/competition/evaluate", headers=request_headers, json=body).json()["run"]["id"] == run_id
            assert run_once(JobStore(database))
            replay = player.get(f"/api/v1/runs/{run_id}/replay").json()
            assert replay["dataset_id"] == TRAINING_DATASET_ID
            assert replay["price_mode"] == "open-close"
            assert len(replay["days"]) == 20
            assert set(replay["days"][0]) == {"trading_date", "quotes"}
            assert set(replay["days"][0]["quotes"][0]) == {"asset_id", "open", "close", "suspended"}
            trace = player.get(f"/api/v1/runs/{run_id}/trace")
            assert trace.status_code == 200
            assert "attachment" in trace.headers["content-disposition"]
            events = [json.loads(line) for line in trace.text.splitlines()]
            assert {event["type"] for event in events} >= {"RUN", "METADATA", "DECISION", "ACCOUNT", "TRADE", "METRICS"}
            decisions = [event for event in events if event["type"] == "DECISION"]
            assert decisions[0]["snapshot"]["decision_at"]
            assert decisions[0]["snapshot"]["factors"]
            assert events[0]["spec"]["parameters"] == submission["source"]["parameters"]
            assert player.get(f"/api/v1/runs/{run_id}/trace", headers={"X-Demo-Team": other["id"]}).status_code == 403
            assert admin.post("/api/v1/competition/finalize").json()["stage"] == "FINAL"
            assert player.post("/api/v1/submissions", json={
                "name": "截止后提交", "team_id": team["id"], "source": submission["source"],
            }).status_code == 409
            assert admin.post("/api/v1/submissions", json={"name": "无队伍绕过", "source": submission["source"]}).status_code == 409
            assert player.post("/api/v1/competition/evaluate", headers={"Idempotency-Key": str(uuid4())}, json=body).status_code == 403
            assert player.post("/api/v1/runs", headers={"Idempotency-Key": str(uuid4())}, json={
                "submission_id": submission["id"], "dataset_id": TRAINING_DATASET_ID,
            }).status_code == 409
            assert player.get(f"/api/v1/runs/{run_id}/trace").status_code == 200
            assert admin.post("/api/v1/competition/evaluate", headers={"Idempotency-Key": str(uuid4())}, json=body).status_code == 422
            final = admin.post("/api/v1/competition/evaluate", headers={"Idempotency-Key": str(uuid4())}, json={}).json()
            assert final["kind"] == "final"
            assert final["batch_id"]
            store = JobStore(database)
            while run_once(store):
                pass
            private = admin.get("/api/v1/competition").json()["batches"][0]
            own_test = next(item for item in private["entries"] if item["team_id"] == team["id"])
            assert player.get("/api/v1/competition").json()["batches"][0]["entries"] == []
            assert player.get(f"/api/v1/runs/{own_test['run']['id']}/result").status_code == 403
            assert player.get(f"/api/v1/runs/{own_test['run']['id']}/replay").status_code == 403
            assert player.post(f"/api/v1/competition/batches/{final['batch_id']}/publish").status_code == 403
            assert admin.post(f"/api/v1/competition/batches/{final['batch_id']}/publish").status_code == 200
            published = player.get("/api/v1/competition").json()["batches"][0]
            assert len(published["entries"]) == 5
            assert all(item["submission"] is None for item in published["entries"] if item["team_id"] != team["id"])
            assert player.get(f"/api/v1/runs/{own_test['run']['id']}/result").status_code == 200
            assert player.get(f"/api/v1/runs/{own_test['run']['id']}/trace").status_code == 200
            assert player.get(f"/api/v1/runs/{own_test['run']['id']}/replay").status_code == 200
            other_test = next(item for item in private["entries"] if item["team_id"] != team["id"])
            assert player.get(f"/api/v1/runs/{other_test['run']['id']}/replay").status_code == 403


def test_server_clock_freezes_at_deadline_and_denies_late_debug(tmp_path: Path, monkeypatch) -> None:
    clock = datetime(2026, 11, 28, 1, 0, tzinfo=UTC)
    monkeypatch.setattr(CompetitionStore, "now", lambda self: clock)
    database = tmp_path / "clock.sqlite3"
    with TestClient(create_app(database), headers=ORGANIZER) as client:
        seeded = client.post("/api/v1/competition/demo").json()
        schedule = {"debug_start": (clock - timedelta(minutes=1)).isoformat(),
                    "debug_end": (clock + timedelta(minutes=1)).isoformat(),
                    "final_end": (clock + timedelta(minutes=2)).isoformat()}
        assert client.put("/api/v1/competition/schedule", json=schedule).status_code == 200
        team = seeded["teams"][0]
        source = seeded["submissions"][0]["source"]
        clock += timedelta(seconds=59)
        created = client.post("/api/v1/submissions", json={"name": "截止前版本", "team_id": team["id"], "source": source})
        assert created.status_code == 201
        # Test the equality boundary before any snapshot request materializes the freeze.
        clock += timedelta(seconds=1)
        assert client.post("/api/v1/submissions", json={"name": "截止时版本", "team_id": team["id"], "source": source}).status_code == 409
        assert client.put(f"/api/v1/teams/{team['id']}/final-selection", json={"submission_id": created.json()["id"]}).status_code == 409
        assert client.post("/api/v1/runs", headers={"Idempotency-Key": str(uuid4())}, json={
            "submission_id": created.json()["id"], "dataset_id": TRAINING_DATASET_ID,
        }).status_code == 409
        snapshot = client.get("/api/v1/competition").json()
        assert snapshot["stage"] == "FINAL"
        assert not snapshot["allowed_actions"]["submit"]
        assert not snapshot["allowed_actions"]["debug"]
        assert snapshot["allowed_actions"]["final_test"]
        response = client.post("/api/v1/competition/evaluate", headers={"Idempotency-Key": str(uuid4())}, json={})
        assert response.status_code == 202
        clock += timedelta(minutes=1)
        assert client.get("/api/v1/competition").json()["stage"] == "CLOSED"
    with TestClient(create_app(database), headers=ORGANIZER) as client:
        assert client.get("/api/v1/competition").json()["stage"] == "CLOSED"


def test_pre_start_rejection_schedule_validation_and_missing_final_selection(tmp_path: Path, monkeypatch) -> None:
    clock = datetime(2026, 11, 28, 1, 0, tzinfo=UTC)
    monkeypatch.setattr(CompetitionStore, "now", lambda self: clock)
    database = tmp_path / "clock.sqlite3"
    with TestClient(create_app(database), headers=ORGANIZER) as client:
        schedule = {"debug_start": (clock + timedelta(minutes=1)).isoformat(),
                    "debug_end": (clock + timedelta(minutes=2)).isoformat(),
                    "final_end": (clock + timedelta(minutes=3)).isoformat()}
        assert client.put("/api/v1/competition/schedule", json=schedule).json()["stage"] == "SCHEDULED"
        assert client.post("/api/v1/teams", json={"name": "未开放队伍"}).status_code == 409
        assert client.put("/api/v1/competition/schedule", json={**schedule, "debug_end": schedule["debug_start"]}).status_code == 422
        clock += timedelta(minutes=1)
        first = client.post("/api/v1/teams", json={"name": "有提交队伍"}).json()
        client.post("/api/v1/teams", json={"name": "未提交队伍"})
        submitted = client.post("/api/v1/submissions", json={
            "team_id": first["id"], "name": "自动选择版本", "source": {"kind": "baseline", "baseline_id": "cash"},
        }).json()
        clock += timedelta(minutes=1)
        snapshot = client.get("/api/v1/competition").json()
        assert snapshot["teams"][0]["selected_submission_id"] == submitted["id"]
        response = client.post("/api/v1/competition/evaluate", headers={"Idempotency-Key": str(uuid4())}, json={})
        assert response.status_code == 202
        batch = client.get("/api/v1/competition").json()["batches"][0]
        assert batch["total"] == 1
        assert batch["excluded_teams"] == ["未提交队伍"]


def test_manual_cutoff_keeps_accepted_submissions_with_identical_clock_ticks(tmp_path: Path, monkeypatch) -> None:
    clock = datetime(2026, 11, 28, 1, 0, tzinfo=UTC)
    monkeypatch.setattr(CompetitionStore, "now", lambda self: clock)
    with TestClient(create_app(tmp_path / "same-tick.sqlite3"), headers=ORGANIZER) as client:
        assert len(client.post("/api/v1/competition/demo").json()["teams"]) == 5
        assert client.post("/api/v1/competition/finalize").status_code == 200
        response = client.post("/api/v1/competition/evaluate", headers={"Idempotency-Key": str(uuid4())}, json={})
        assert response.status_code == 202
        batch = client.get("/api/v1/competition").json()["batches"][0]
        assert batch["total"] == 5
        assert batch["excluded_teams"] == []
