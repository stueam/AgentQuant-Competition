import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentquant.api import create_app
from agentquant.datasets import DatasetManifest, QualityReport, SourceBatch, demo_factor_package, register_dataset, registry_root
from agentquant.demo import load_dataset
from agentquant.evaluator import MarketDataError
from agentquant.scoring import DEMO_SCORING
from agentquant.worker import run_once


def register_fixture(dataset_id: str, partition="validation", *, teams=None, dataset=None, package=None, arrived_at=None):
    demo_id = "synthetic-official-v1" if partition == "official" else "synthetic-v1"
    dataset = (dataset or load_dataset(demo_id)).model_copy(update={"id": dataset_id, "factor_columns": frozenset({"f001"})})
    snapshot = dataset.model_dump_json().encode()
    package = (package or demo_factor_package()).model_copy(update={"id": dataset_id})
    public = package.model_dump_json().encode() if partition != "official" else None
    report = QualityReport(dataset_id=dataset_id, status="passed", checks={"coverage": True}).model_dump_json().encode()
    manifest = DatasetManifest(
        id=dataset_id, name=dataset_id, partition=partition, source="test data",
        availability_policy="mock event time", source_batches=(
            SourceBatch(id="batch-1", arrived_at=arrived_at or datetime(2026, 2, 10, 12, tzinfo=UTC),
                        sha256=sha256(snapshot).hexdigest()),
        ),
        trading_dates=tuple(day.trading_date for day in dataset.days),
        column_dictionary=package.columns, evaluation_sha256=sha256(snapshot).hexdigest(),
        public_sha256=sha256(public).hexdigest() if public else None, quality_report_sha256=sha256(report).hexdigest(),
        eligible_teams=teams,
    )
    register_dataset(manifest, public=public, evaluation=snapshot, quality_report=report)
    return manifest


def test_public_factor_contract_has_no_execution_market_fields() -> None:
    package = demo_factor_package().model_dump(mode="json")
    assert set(package) == {"schema_version", "id", "columns", "trading_dates", "rows"}
    assert set(package["rows"][0]) == {"trading_date", "asset_id", "available_at", "values"}


def test_registered_data_are_immutable_and_validated(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AGENTQUANT_DATA_ROOT", str(tmp_path))
    manifest = register_fixture("validation-2026")
    assert load_dataset(manifest.id, manifest.evaluation_sha256).factor_columns == frozenset({"f001"})
    assert register_fixture(manifest.id) == manifest
    with pytest.raises(ValueError, match="immutable"):
        register_fixture(manifest.id, teams=("team-a",))
    with pytest.raises(ValidationError):
        DatasetManifest.model_validate({**manifest.model_dump(), "partition": "official"})
    (registry_root() / "objects" / manifest.evaluation_sha256).write_text("{}")
    with pytest.raises(MarketDataError, match="checksum"):
        load_dataset(manifest.id, manifest.evaluation_sha256)


@pytest.mark.parametrize("mismatch", ["value", "time", "missing_row", "extra_row"])
def test_validation_registration_rejects_inconsistent_factor_packages(tmp_path, monkeypatch, mismatch) -> None:
    monkeypatch.setenv("AGENTQUANT_DATA_ROOT", str(tmp_path / "registry"))
    package = demo_factor_package()
    first, *rest = package.rows
    if mismatch == "value":
        rows = (first.model_copy(update={"values": {"f001": -0.7}}), *rest)
    elif mismatch == "time":
        rows = (first.model_copy(update={"available_at": first.available_at + timedelta(minutes=1)}), *rest)
    elif mismatch == "missing_row":
        rows = tuple(rest)
    else:
        rows = (*package.rows, first.model_copy(update={"asset_id": "A999"}))
    with pytest.raises(ValueError, match="validation factor"):
        register_fixture("bad-validation", package=package.model_copy(update={"rows": rows}))
    assert not registry_root().exists()


def test_registered_validation_and_official_runs(tmp_path, monkeypatch, sign_in) -> None:
    monkeypatch.setenv("AGENTQUANT_DATA_ROOT", str(tmp_path / "registry"))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    app = create_app(tmp_path / "jobs.sqlite3", allow_demo=False, clock=lambda: now)
    root = "/api/v1"
    contest = f"{root}/competitions/track-2"
    admin = f"{root}/admin"
    with TestClient(app) as owner, TestClient(app) as other, TestClient(app) as organizer:
        sign_in(owner, "owner")
        sign_in(other, "other")
        sign_in(organizer, "organizer", "organizer")
        team_id = owner.post(f"{root}/teams", json={"name": "Authorized"}).raise_for_status().json()["id"]
        other.post(f"{root}/teams", json={"name": "Unauthorized"}).raise_for_status()
        validation = register_fixture("validation-2026", teams=(team_id,))
        official = register_fixture("official-2026", "official")
        fixture = load_dataset("synthetic-official-v1")
        cutoff = fixture.days[-1].decision_at
        config = {
            "validation_deadline": "2026-02-01T08:00:00Z",
            "official_ready_at": "2026-02-11T08:00:00Z",
            "daily_validation_limit": 10, "quant_weight_bps": 7000, "official_dataset_id": official.id,
            "official_first_date": official.trading_dates[0].isoformat(),
            "official_last_date": official.trading_dates[-1].isoformat(),
            "official_trading_dates": [day.isoformat() for day in official.trading_dates],
            "official_last_decision_at": cutoff.isoformat(),
            "trading_rules": {"version": "audited-v1", "initial_cash": "75000.00", "fee_bps": 3, "lot_size": 100},
            "report_deadline": "2026-02-11T08:00:00Z",
            "scoring_rules": DEMO_SCORING.model_copy(update={"version": "audited-score-v1"}).model_dump(mode="json"),
        }
        config_path = f"{admin}/competitions/track-2"
        early_ready = cutoff.replace(hour=0, minute=1).isoformat()
        assert organizer.put(config_path, json={**config, "official_ready_at": early_ready}).status_code == 422
        assert organizer.put(config_path, json={
            **config, "official_ready_at": early_ready, "official_last_decision_at": early_ready,
        }).status_code == 422
        assert organizer.put(config_path, json={**config, "official_trading_dates": None}).status_code == 422
        assert organizer.put(config_path, json={**config, "official_last_decision_at": None}).status_code == 422
        organizer.put(config_path, json=config).raise_for_status()
        dataset_url = f"{contest}/datasets/{validation.id}/download"
        assert other.get(dataset_url).status_code == 404
        assert owner.get(dataset_url).raise_for_status().json()["id"] == validation.id
        download_links = f"{root}/download-links"
        download_request = {"kind": "dataset", "id": validation.id}
        assert other.post(download_links, json=download_request).status_code == 404
        link = owner.post(download_links, json=download_request).raise_for_status().json()
        assert other.get(link["path"]).status_code == 404
        assert owner.get(link["path"]).raise_for_status().json()["id"] == validation.id
        now = datetime.fromisoformat(link["expires_at"])
        assert owner.get(link["path"]).status_code == 404
        assert owner.get(f"{contest}/datasets/{official.id}/download").status_code == 404
        sub = owner.post(f"{root}/submissions", json={
            "name": "Cash", "source": {"kind": "baseline", "baseline_id": "cash"},
        }).raise_for_status().json()
        run = owner.post(f"{root}/runs", json={
            "submission_id": sub["id"], "dataset_id": validation.id,
        }, headers={"Idempotency-Key": "validation"}).raise_for_status().json()
        assert run_once(app.state.jobs)
        result = owner.get(f"{root}/runs/{run['id']}/result").raise_for_status().json()
        assert result["metrics"]["initial_cash"] == "75000.00"
        owner.put(f"{contest}/final-selection", json={"submission_id": sub["id"], "revision": 0}).raise_for_status()
        now = datetime(2026, 2, 11, 8, tzinfo=UTC)
        organizer.post(f"{admin}/competitions/track-2/freeze").raise_for_status()
        batch = organizer.post(f"{admin}/official-runs").raise_for_status().json()
        assert batch["dataset_sha256"] == official.evaluation_sha256
        assert run_once(app.state.jobs)
        run_id = batch["runs"][0]["run"]["id"]
        result = organizer.get(f"{admin}/runs/{run_id}/result").raise_for_status().json()
        assert result["metrics"]["initial_cash"] == "75000.00"

        exclusion = {"status": "REPORT_MISSING", "reason": "Missing approved report"}
        organizer.put(f"{admin}/runs/{run_id}/leaderboard-exclusion", json=exclusion).raise_for_status()
        original = organizer.post(f"{admin}/leaderboards").raise_for_status().json()
        organizer.post(f"{admin}/leaderboards/{original['id']}/publish").raise_for_status()

        endpoint = f"{admin}/official-runs/corrections"
        correction = {"supersedes": batch["id"], "reason": "Approved correction"}
        sparse = fixture.model_copy(update={"days": (fixture.days[0], fixture.days[-1])})
        wrong_cutoff = fixture.model_copy(update={"days": (
            *fixture.days[:-1], fixture.days[-1].model_copy(update={"decision_at": cutoff - timedelta(minutes=1)}),
        )})
        invalid = (
            register_fixture("official-missing-dates", "official", dataset=sparse),
            register_fixture("official-wrong-cutoff", "official", dataset=wrong_cutoff),
            register_fixture("official-not-arrived", "official", arrived_at=now + timedelta(seconds=1)),
        )
        for manifest in invalid:
            response = organizer.post(endpoint, json={**correction, "dataset_id": manifest.id})
            assert response.status_code == 409 and response.json()["code"] == "OFFICIAL_DATA_NOT_READY"
        corrected = register_fixture("official-2026-corrected", "official")
        correction_request = {**correction, "dataset_id": corrected.id}
        correction = organizer.post(endpoint, json=correction_request).raise_for_status().json()
        assert correction["supersedes"] == batch["id"]
        assert correction["dataset_sha256"] == corrected.evaluation_sha256
        assert organizer.post(endpoint, json=correction_request).json()["id"] == correction["id"]
        assert organizer.post(endpoint, json={**correction_request, "reason": "Different request"}).status_code == 409
        assert owner.get(f"{contest}/leaderboard").json()["id"] == original["id"]
        assert run_once(app.state.jobs)
        revised_run = correction["runs"][0]["run"]["id"]
        organizer.put(f"{admin}/runs/{revised_run}/leaderboard-exclusion", json=exclusion).raise_for_status()
        revised = organizer.post(f"{admin}/leaderboards").raise_for_status().json()
        organizer.post(f"{admin}/leaderboards/{revised['id']}/publish").raise_for_status()
        assert owner.get(f"{contest}/leaderboard").json()["id"] == revised["id"]
        assert owner.get(f"{contest}/leaderboards/{original['id']}").json()["id"] == original["id"]


def test_legacy_official_calendar_can_be_completed_after_freeze(tmp_path, monkeypatch, sign_in):
    monkeypatch.setenv("AGENTQUANT_DATA_ROOT", str(tmp_path / "registry"))
    official = register_fixture("legacy-official", "official")
    fixture = load_dataset("synthetic-official-v1")
    old = {
        "validation_deadline": "2026-02-01T08:00:00Z", "official_ready_at": "2026-02-10T00:01:00+08:00",
        "daily_validation_limit": 10, "quant_weight_bps": 7000, "official_dataset_id": official.id,
        "official_first_date": official.trading_dates[0].isoformat(),
        "official_last_date": official.trading_dates[-1].isoformat(),
        "trading_rules": {"version": "legacy-trades", "initial_cash": "75000.00", "fee_bps": 3, "lot_size": 100},
        "scoring_rules": DEMO_SCORING.model_copy(update={"version": "legacy-score"}).model_dump(mode="json"),
        "report_deadline": "2026-03-01T08:00:00Z",
    }
    now = datetime(2026, 1, 1, tzinfo=UTC)
    app = create_app(tmp_path / "legacy.sqlite3", allow_demo=False, clock=lambda: now)
    config_path = "/api/v1/admin/competitions/track-2"
    endpoint = config_path + "/official-calendar"
    with TestClient(app) as admin, TestClient(app) as owner:
        sign_in(admin, "admin", "organizer")
        sign_in(owner, "owner")
        owner.post("/api/v1/teams", json={"name": "Legacy team"}).raise_for_status()
        with app.state.jobs.connect() as db:
            db.execute("INSERT INTO competition_settings (id, record) VALUES (1, ?)", (json.dumps(old),))
        submission = owner.post("/api/v1/submissions", json={
            "name": "Cash", "source": {"kind": "baseline", "baseline_id": "cash"},
        }).raise_for_status().json()
        owner.put("/api/v1/competitions/track-2/final-selection", json={
            "submission_id": submission["id"], "revision": 0,
        }).raise_for_status()
        now = datetime(2026, 2, 11, 8, tzinfo=UTC)
        frozen = admin.post(config_path + "/freeze").raise_for_status().json()
        assert admin.post("/api/v1/admin/official-runs").json()["code"] == "OFFICIAL_DATA_NOT_READY"
        completed = {
            "official_trading_dates": [day.isoformat() for day in official.trading_dates],
            "official_last_decision_at": fixture.days[-1].decision_at.isoformat(),
            "official_ready_at": now.isoformat(),
        }
        assert owner.put(endpoint, json=completed).status_code == 403
        assert admin.put(endpoint, json={**completed, "official_trading_dates": completed["official_trading_dates"][1:]}).status_code == 422
        assert admin.put(endpoint, json={**completed, "trading_rules": {}}).status_code == 422
        assert admin.put(endpoint, json={**completed, "official_ready_at": "2026-02-10T00:00:00+08:00"}).status_code == 409
        state = admin.put(endpoint, json=completed).raise_for_status().json()
        for name, value in old.items():
            if name not in ("official_ready_at", "trading_rules", "scoring_rules"):
                assert state["settings"][name] == value
        assert state["settings"]["trading_rules"]["version"] == "legacy-trades"
        assert state["settings"]["scoring_rules"]["version"] == "legacy-score"
        assert admin.post(config_path + "/freeze").json() == frozen
        assert admin.put(endpoint, json=completed).status_code == 200
        assert admin.put(endpoint, json={**completed, "official_ready_at": (now + timedelta(days=1)).isoformat()}).status_code == 409
        batch = admin.post("/api/v1/admin/official-runs").raise_for_status().json()
        assert batch["dataset_id"] == official.id and run_once(app.state.jobs)
        assert admin.get(f"/api/v1/admin/runs/{batch['runs'][0]['run']['id']}/result").status_code == 200
        assert admin.put(endpoint, json=completed).status_code == 200
        with app.state.jobs.connect() as db:
            assert db.execute("SELECT count(*) FROM audit_events WHERE action='complete_official_calendar'").fetchone()[0] == 1


def test_backup_restores_registered_dataset_and_result(tmp_path, monkeypatch) -> None:
    from agentquant.backup import create_backup, verify_backup
    from agentquant.contracts import CreateRun, CreateSubmission
    from agentquant.jobs import JobStore

    database = tmp_path / "live.sqlite3"
    monkeypatch.setenv("AGENTQUANT_DB", str(database))
    monkeypatch.setenv("AGENTQUANT_DATA_ROOT", str(tmp_path / "live-datasets"))
    manifest = register_fixture("validation-backup")
    store = JobStore(database)
    team = "fixture-team"
    sub = store.create_submission(CreateSubmission(
        name="Cash", source={"kind": "baseline", "baseline_id": "cash"},
    ), team)
    run = store.create_run(
        CreateRun(submission_id=sub.id, dataset_id=manifest.id), "run", "demo-v1", team,
        dataset_sha256=manifest.evaluation_sha256,
    )
    assert run is not None and run_once(store)
    destination = tmp_path / "restore-target"
    create_backup(destination)
    verify_backup(destination)
    monkeypatch.setenv("AGENTQUANT_DB", str(destination / "jobs.sqlite3"))
    monkeypatch.setenv("AGENTQUANT_DATA_ROOT", str(destination / "datasets"))
    restored = JobStore(destination / "jobs.sqlite3")
    assert restored.get_run(run.id, team) == store.get_run(run.id, team)
    assert load_dataset(manifest.id, manifest.evaluation_sha256).id == manifest.id
