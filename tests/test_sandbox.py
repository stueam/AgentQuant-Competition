import io
import json
import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from agentquant.api import create_app
from agentquant.datasets import DatasetManifest, QualityReport, SourceBatch, demo_factor_package, register_dataset
from agentquant.demo import load_dataset
from agentquant.worker import run_once


def strategy_archive(source: str) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"sdk_version": "1", "entrypoint": "strategy.py"}))
        archive.writestr("strategy.py", source)
    return buffer.getvalue()


@pytest.mark.skipif(not os.environ.get("AGENTQUANT_TEST_IMAGE"), reason="requires a locally built sandbox image")
def test_archive_runs_in_sandbox_without_smoke_before_validation_and_freeze(tmp_path, sign_in, monkeypatch) -> None:
    monkeypatch.setenv("AGENTQUANT_SANDBOX_SETTINGS", json.dumps({"image": os.environ["AGENTQUANT_TEST_IMAGE"]}))
    now = datetime(2026, 1, 1, tzinfo=UTC)
    app = create_app(tmp_path / "jobs.sqlite3", allow_demo=False, clock=lambda: now)
    with TestClient(app) as owner, TestClient(app) as organizer:
        sign_in(owner, "entrant")
        owner.post("/api/v1/teams", json={"name": "Sandbox test"}).raise_for_status()
        sign_in(organizer, "organizer", "organizer")
        competition = "/api/v1/competitions/track-2"
        assert organizer.post("/api/v1/admin/official-runs").status_code == 409
        organizer.put("/api/v1/admin/competitions/track-2", json={
            "validation_deadline": (now + timedelta(days=1)).isoformat(),
            "official_ready_at": (now + timedelta(days=2)).isoformat(),
            "official_dataset_id": "synthetic-official-v1",
            "daily_validation_limit": 10, "quant_weight_bps": 7000,
        }).raise_for_status()
        archive = strategy_archive("""
import importlib.util
import os
import pathlib

def initialize(context):
    assert os.getuid() == 65534
    assert not pathlib.Path("/workspace").exists()
    assert importlib.util.find_spec("agentquant.jobs") is None
    assert not os.environ.get("AGENTQUANT_DB")
    assert not os.environ.get("HTTPS_PROXY")
    assert set(os.listdir("/sys/class/net")) <= {"lo"}
    assert not pathlib.Path("/var/run/docker.sock").exists()
    try:
        pathlib.Path("/strategy/marker").touch()
    except OSError:
        pass
    else:
        raise AssertionError("strategy files are writable")
    pathlib.Path("/tmp/marker").write_text("ok")

def on_day(snapshot):
    assert pathlib.Path("/tmp/marker").read_text() == "ok"
    return {"action": "KEEP"}
""")
        upload = owner.post("/api/v1/uploads", json={
            "size_bytes": len(archive), "sha256": sha256(archive).hexdigest(),
        }).raise_for_status().json()
        upload_path = f"/api/v1/uploads/{upload['id']}"
        owner.put(f"{upload_path}/content", content=archive, headers={
            "Content-Type": "application/zip",
        }).raise_for_status()
        owner.post(f"{upload_path}/complete", headers={"Idempotency-Key": "upload"}).raise_for_status()
        submission = owner.post("/api/v1/submissions", json={
            "name": "Sandbox test", "source": {"kind": "archive", "upload_id": upload["id"]},
        }).raise_for_status().json()
        run_request = {"submission_id": submission["id"], "dataset_id": "synthetic-v1"}
        readiness = f"/api/v1/submissions/{submission['id']}/smoke-tests/latest"
        assert owner.get(readiness).raise_for_status().json() == {"configured": True, "passed": False, "latest": None}
        validation = owner.post(
            "/api/v1/runs", json=run_request, headers={"Idempotency-Key": "validation"},
        ).raise_for_status().json()
        assert run_once(app.state.jobs)
        result = owner.get(f"/api/v1/runs/{validation['id']}/result").raise_for_status().json()
        assert result["trades"] == []
        assert owner.get(readiness).raise_for_status().json()["passed"] is False
        owner.put(f"{competition}/final-selection", json={
            "submission_id": submission["id"], "revision": 0,
        }).raise_for_status()
        now += timedelta(days=2)
        organizer.post("/api/v1/admin/competitions/track-2/freeze").raise_for_status()
        receipt = owner.get(f"{competition}/freeze-receipt").raise_for_status().json()
        assert receipt["archive"]["artifact_sha256"] == upload["sha256"]
        batch = organizer.post("/api/v1/admin/official-runs").raise_for_status().json()
        assert run_once(app.state.jobs)
        run_id = batch["runs"][0]["run"]["id"]
        result = organizer.get(f"/api/v1/admin/runs/{run_id}/result").raise_for_status().json()
        assert result["metrics"]["final_equity"] == "100000.00"
        assert owner.get(f"/api/v1/admin/runs/{run_id}/trace").status_code == 403
        trace = organizer.get(f"/api/v1/admin/runs/{run_id}/trace").raise_for_status()
        assert json.loads(trace.text.splitlines()[0])["kind"] == "official"


@pytest.mark.skipif(not os.environ.get("AGENTQUANT_TEST_IMAGE"), reason="requires a locally built sandbox image")
def test_zip_can_validate_under_volume_rules_after_optional_sample_fails(tmp_path, monkeypatch, sign_in):
    monkeypatch.setenv("AGENTQUANT_DATA_ROOT", str(tmp_path / "datasets"))
    monkeypatch.setenv("AGENTQUANT_SANDBOX_SETTINGS", json.dumps({"image": os.environ["AGENTQUANT_TEST_IMAGE"]}))
    original = load_dataset("synthetic-v1")
    dataset_id = "volume-validation"
    days = tuple(day.model_copy(update={"market": tuple(
        row.model_copy(update={"opening_volume": 100_000}) for row in day.market
    )}) for day in original.days)
    dataset = original.model_copy(update={"id": dataset_id, "days": days, "factor_columns": frozenset({"f001"})})
    snapshot = dataset.model_dump_json().encode()
    public = demo_factor_package().model_copy(update={"id": dataset_id}).model_dump_json().encode()
    quality = QualityReport(dataset_id=dataset_id, status="passed", checks={"fixture": True}).model_dump_json().encode()
    register_dataset(DatasetManifest(
        id=dataset_id, name="Volume fixture", partition="validation", source="fixture", availability_policy="fixture",
        trading_dates=tuple(day.trading_date for day in days), column_dictionary=demo_factor_package().columns,
        public_sha256=sha256(public).hexdigest(), evaluation_sha256=sha256(snapshot).hexdigest(),
        quality_report_sha256=sha256(quality).hexdigest(), source_batches=(
            SourceBatch(id="fixture", arrived_at=datetime(2026, 1, 9, tzinfo=UTC), sha256=sha256(snapshot).hexdigest()),
        ),
    ), public=public, evaluation=snapshot, quality_report=quality)
    app = create_app(tmp_path / "jobs.sqlite3", allow_demo=False, clock=lambda: datetime(2026, 1, 9, tzinfo=UTC))
    with TestClient(app) as owner, TestClient(app) as admin:
        sign_in(owner, "owner")
        sign_in(admin, "organizer", "organizer")
        owner.post("/api/v1/teams", json={"name": "Volume team"}).raise_for_status()
        admin.put("/api/v1/admin/competitions/track-2", json={
            "validation_deadline": "2026-02-01T08:00:00Z", "official_ready_at": "2026-02-02T08:00:00Z",
            "official_dataset_id": "synthetic-official-v1", "daily_validation_limit": 10, "quant_weight_bps": 7000,
            "trading_rules": {"version": "volume-v1", "initial_cash": "100000", "fee_bps": 2, "lot_size": 100, "max_participation_bps": 1000},
        }).raise_for_status()
        content = (Path(__file__).resolve().parents[1] / "entrants/agentquant-strategy-v1.zip").read_bytes()
        upload = owner.post("/api/v1/uploads", json={"size_bytes": len(content), "sha256": sha256(content).hexdigest()}).raise_for_status().json()
        path = f"/api/v1/uploads/{upload['id']}"
        owner.put(path + "/content", content=content, headers={"Content-Type": "application/zip"}).raise_for_status()
        owner.post(path + "/complete", headers={"Idempotency-Key": "volume-upload"}).raise_for_status()
        submission = owner.post("/api/v1/submissions", json={
            "name": "Volume ZIP", "source": {"kind": "archive", "upload_id": upload["id"]},
        }).raise_for_status().json()
        smoke = owner.post(f"/api/v1/submissions/{submission['id']}/smoke-tests", headers={"Idempotency-Key": "optional-smoke"}).raise_for_status().json()
        assert run_once(app.state.jobs)
        assert owner.get(f"/api/v1/smoke-tests/{smoke['id']}").json()["error"]["code"] == "DATA_FAILED"
        run = owner.post("/api/v1/runs", json={"submission_id": submission["id"], "dataset_id": dataset_id},
                         headers={"Idempotency-Key": "volume-validation"}).raise_for_status().json()
        assert run_once(app.state.jobs)
        result = owner.get(f"/api/v1/runs/{run['id']}/result").raise_for_status().json()
        assert result["trades"] and all(trade["shares"] <= 10_000 for trade in result["trades"])
        assert owner.get(f"/api/v1/submissions/{submission['id']}/smoke-tests/latest").json()["passed"] is False
        owner.put("/api/v1/competitions/track-2/final-selection", json={"submission_id": submission["id"], "revision": 0}).raise_for_status()
