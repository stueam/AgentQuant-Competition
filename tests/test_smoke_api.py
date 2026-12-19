"""Cover optional smoke evaluation over HTTP with a deterministic local strategy."""

from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

from fastapi.testclient import TestClient

from agentquant import worker
from agentquant.api import create_app
from agentquant.demo import CashStrategy
from agentquant.strategy_package import SandboxSettings
from test_sandbox import strategy_archive


def test_smoke_submission_lifecycle(tmp_path, sign_in, monkeypatch):
    settings = SandboxSettings(image='sha256:' + 'a' * 64)
    monkeypatch.setenv('AGENTQUANT_SANDBOX_SETTINGS', settings.model_dump_json())
    archive = strategy_archive('# fixture')

    @contextmanager
    def local_strategy(content, runtime):
        assert content == archive
        assert runtime.sandbox == settings
        yield CashStrategy()

    monkeypatch.setattr(worker, 'open_strategy', local_strategy)
    app = create_app(tmp_path / 'jobs.sqlite3', allow_demo=False)
    with TestClient(app) as client:
        sign_in(client, 'smoke-user')
        client.post('/api/v1/teams', json={'name': 'Smoke team'}).raise_for_status()
        upload = client.post('/api/v1/uploads', json={
            'size_bytes': len(archive), 'sha256': sha256(archive).hexdigest(),
        }).raise_for_status().json()
        path = f"/api/v1/uploads/{upload['id']}"
        client.put(path + '/content', content=archive, headers={'Content-Type': 'application/zip'}).raise_for_status()
        client.post(path + '/complete', headers={'Idempotency-Key': 'upload'}).raise_for_status()
        submission = client.post('/api/v1/submissions', json={
            'name': 'smoke', 'source': {'kind': 'archive', 'upload_id': upload['id']},
        }).raise_for_status().json()
        detail = f"/api/v1/submissions/{submission['id']}"
        assert client.get(detail).raise_for_status().json() == submission
        smoke = detail + '/smoke-tests'
        latest = smoke + '/latest'
        assert client.get(latest).json() == {'configured': True, 'passed': False, 'latest': None}
        key = {'Idempotency-Key': 'smoke'}
        created = client.post(smoke, headers=key).raise_for_status().json()
        assert client.post(smoke, headers=key).json()['id'] == created['id']
        assert worker.run_once(app.state.jobs)
        status = client.get(f"/api/v1/smoke-tests/{created['id']}").raise_for_status().json()
        assert status['status'] == 'SUCCEEDED'
        assert client.get(latest).json() == {'configured': True, 'passed': True, 'latest': status}
        assert client.get(f"/api/v1/runs/{created['id']}").status_code == 404
        assert not worker.run_once(app.state.jobs)
        app.state.sandbox = None
        assert client.get(latest).json() == {'configured': False, 'passed': False, 'latest': status}
        assert client.post(smoke, headers=key).json()['code'] == 'SANDBOX_UNAVAILABLE'


def test_unknown_submission_and_smoke_identifiers(tmp_path, sign_in, monkeypatch):
    monkeypatch.setenv('AGENTQUANT_SANDBOX_SETTINGS', SandboxSettings(image='sha256:' + 'b' * 64).model_dump_json())
    with TestClient(create_app(tmp_path / 'jobs.sqlite3', allow_demo=False)) as client:
        sign_in(client, 'smoke-missing')
        client.post('/api/v1/teams', json={'name': 'Missing team'}).raise_for_status()
        missing = f'/api/v1/submissions/{uuid4()}'
        assert client.get(missing).status_code == 404
        assert client.get(missing + '/smoke-tests/latest').status_code == 404
        assert client.get(f'/api/v1/smoke-tests/{uuid4()}').status_code == 404
        headers = {'Idempotency-Key': 'missing'}
        assert client.post(missing + '/smoke-tests', headers=headers).status_code == 404
        baseline = client.post('/api/v1/submissions', json={
            'name': 'cash', 'source': {'kind': 'baseline', 'baseline_id': 'cash'},
        }).raise_for_status().json()
        url = f"/api/v1/submissions/{baseline['id']}/smoke-tests"
        assert client.post(url, headers=headers).json()['code'] == 'ARCHIVE_MANIFEST_REQUIRED'
