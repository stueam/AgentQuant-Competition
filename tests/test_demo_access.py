from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from agentquant.api import create_app
from agentquant.competition import CompetitionStore
from agentquant.jobs import JobStore
from agentquant.worker import run_once


def test_organizer_selects_modes_and_player_access_stays_bound(tmp_path: Path, monkeypatch) -> None:
    clock = datetime(2026, 11, 28, 1, tzinfo=UTC)
    monkeypatch.setattr(CompetitionStore, 'now', lambda self: clock)
    database = tmp_path / 'mode.sqlite3'
    with TestClient(create_app(database), headers={'X-Demo-Role': 'organizer'}) as organizer:
        seeded = organizer.post('/api/v1/competition/demo').json()
        team, other = seeded['teams'][:2]
        access = organizer.post('/api/v1/demo/player-access', json={'team_id': team['id']}).json()
        token = access['token']
        selected = organizer.put('/api/v1/competition/mode', json={'mode': 'debug'}).json()
        assert selected['stage'] == 'DEBUG'
        assert selected['mode_control'] == 'manual'
        clock += timedelta(days=30)
        assert organizer.get('/api/v1/competition').json()['stage'] == 'DEBUG'
        with TestClient(create_app(database), headers={'X-Demo-Access': token}) as player:
            snapshot = player.get('/api/v1/competition').json()
            assert snapshot['viewer']['team_id'] == team['id']
            assert snapshot['team_count'] == 5
            assert not snapshot['allowed_actions']['leaderboard']
            assert len(snapshot['teams']) == 1
            assert all(item['team_id'] == team['id'] for item in snapshot['submissions'])
            assert player.get('/api/v1/competition', headers={'X-Demo-Team': other['id']}).status_code == 403
            assert player.put('/api/v1/competition/mode', headers={'X-Demo-Role': 'organizer'}, json={'mode': 'final'}).status_code == 403
            assert player.post('/api/v1/demo/player-access', json={'team_id': other['id']}).status_code == 403
            other_submission = next(item for item in seeded['submissions'] if item['team_id'] == other['id'])
            assert player.post('/api/v1/competition/evaluate', headers={'Idempotency-Key': str(uuid4())}, json={'submission_id': other_submission['id']}).status_code == 403
            assert player.get('/api/v1/submissions').json() == list(snapshot['submissions'])
            final = organizer.put('/api/v1/competition/mode', json={'mode': 'final'}).json()
            assert final['stage'] == 'FINAL'
            assert final['allowed_actions']['leaderboard']
            assert not player.get('/api/v1/competition').json()['allowed_actions']['final_test']
            assert player.post('/api/v1/competition/evaluate', json={}, headers={'Idempotency-Key': str(uuid4())}).status_code == 403
            own_submission = snapshot['submissions'][0]
            assert player.post('/api/v1/submissions', json={'name': '不能提交', 'team_id': team['id'], 'source': own_submission['source']}).status_code == 409
            batch = organizer.post('/api/v1/competition/evaluate', json={}, headers={'Idempotency-Key': str(uuid4())}).json()
            assert batch['kind'] == 'final'
            assert organizer.put('/api/v1/competition/mode', json={'mode': 'debug'}).status_code == 409
            store = JobStore(database)
            while run_once(store):
                pass
            assert player.get('/api/v1/competition').json()['batches'][0]['entries'] == []
            organizer.post(f"/api/v1/competition/batches/{batch['batch_id']}/publish")
            published = player.get('/api/v1/competition').json()
            assert len(published['batches'][0]['entries']) == 5
            assert all(entry['submission'] is None for entry in published['batches'][0]['entries'] if entry['team_id'] != team['id'])
            returned = organizer.put('/api/v1/competition/mode', json={'mode': 'debug'}).json()
            assert returned['stage'] == 'DEBUG'
            assert returned['round_number'] == selected['round_number'] + 1
            assert returned['batches'][0]['id'] == batch['batch_id']
            assert returned['batches'][0]['entries'] == []
            assert not returned['allowed_actions']['leaderboard']
            player_debug = player.get('/api/v1/competition').json()
            assert player_debug['batches'][0]['entries'] == []
        assert organizer.get('/api/v1/competition', headers={'X-Demo-Access': 'bad-token'}).status_code == 403
        assert organizer.get('/api/v1/competition', headers={'X-Demo-Role': 'player', 'X-Demo-Team': other['id']}).status_code == 403
    with TestClient(create_app(database), headers={'X-Demo-Access': token}) as player:
        assert player.get('/api/v1/competition').json()['teams'][0]['id'] == team['id']
