from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from agentquant.api import create_app
from agentquant.demo import RULES, BuyAndHoldStrategy, load_dataset, months_before
from agentquant.evaluator import MarketDataError, StrategyDecisionError, evaluate
from agentquant.sdk import Borrow, Keep, Target, Weight
from agentquant.scoring import DEMO_SCORING
from agentquant.trading_rules import Rules
from agentquant.worker import run_once
from test_datasets import register_fixture


def test_history_updates_state_without_trading_or_financing():
    dataset = load_dataset('synthetic-year-v1')
    start = date(2025, 12, 1)
    rules = Rules.model_validate({**RULES.model_dump(), 'financing_enabled': True,
                                  'execution_model': 'margin_next_open', 'max_weight_bps': 15000})

    class HistoryStrategy:
        def initialize(self, context):
            self.callbacks = []

        def on_day(self, snapshot):
            self.callbacks.append(snapshot)
            if snapshot.phase == 'warmup':
                assert snapshot.cash == rules.initial_cash and not snapshot.positions
                assert snapshot.loan_principal == snapshot.interest_due == 0
                if not snapshot.orders_enabled:
                    return Keep(financing=Borrow(amount='50000'))
                assert len(self.callbacks) > 200
                return Target(weights=(Weight(asset_id='A001', weight_bps=5000),))
            return Keep()

    strategy = HistoryStrategy()
    result = evaluate(dataset, strategy, rules, scoring_start_date=start)
    expected = tuple(day.trading_date for day in dataset.days if day.trading_date >= start)
    assert tuple(point.trading_date for point in result.equity) == expected
    assert len(result.accounts) == len(expected)
    assert len(strategy.callbacks) == len(dataset.days) - 1
    assert result.input_window.warmup_days == len(dataset.days) - len(expected)
    assert result.input_window.opening_decision.trading_date < start
    assert len(result.trades) == 1 and result.trades[0].trading_date == start
    assert result.metrics.total_interest == result.metrics.final_debt == 0
    assert result.metrics.total_fees == result.trades[0].fee
    assert all(item.trading_date >= start for item in result.decisions)
    assert result.metrics.net_return == result.equity[-1].equity / rules.initial_cash - 1
    for snapshot, day in zip(strategy.callbacks, dataset.days):
        assert snapshot.trading_date == day.trading_date
        assert snapshot.decision_at == day.decision_at
        assert {row.asset_id for row in snapshot.factors} == {
            row.asset_id for row in day.factors if row.available_at <= day.decision_at
        }


def test_invalid_decision_is_rejected_even_when_warmup_orders_are_disabled():
    dataset = load_dataset('synthetic-v1')

    class InvalidStrategy(BuyAndHoldStrategy):
        def on_day(self, snapshot):
            assert snapshot.phase == 'warmup' and not snapshot.orders_enabled
            return {'action': 'INVALID'}

    with pytest.raises(StrategyDecisionError):
        evaluate(dataset, InvalidStrategy(), RULES, scoring_start_date=dataset.days[2].trading_date)


def test_warmup_boundary_preserves_progress_and_order_timing():
    dataset = load_dataset('synthetic-v1')
    dates = [day.trading_date for day in dataset.days]
    progress = []
    callbacks = []

    class RecordingStrategy(BuyAndHoldStrategy):
        def on_day(self, snapshot):
            callbacks.append((snapshot.trading_date, snapshot.phase, snapshot.orders_enabled))
            return super().on_day(snapshot)

    result = evaluate(dataset, RecordingStrategy(), RULES, scoring_start_date=dates[2], on_progress=progress.append)
    assert progress == dates
    assert callbacks == [(dates[0], 'warmup', False), (dates[1], 'warmup', True), (dates[2], 'test', True)]
    assert result.input_window.opening_decision.trading_date == dates[1]
    assert [trade.trading_date for trade in result.trades] == [dates[2]]
    assert [day.trading_date for day in result.decisions] == [dates[2]]


def test_baseline_orders_on_first_test_day_and_invalid_boundaries():
    dataset = load_dataset('synthetic-year-v1')
    start = date(2025, 12, 1)
    original = evaluate(dataset, BuyAndHoldStrategy(), RULES, scoring_start_date=start)
    days = list(dataset.days)
    days[-1] = days[-1].model_copy(update={'factors': ()})
    changed = dataset.model_copy(update={'days': tuple(days)})
    rerun = evaluate(changed, BuyAndHoldStrategy(), RULES, scoring_start_date=start)
    assert original.input_window.opening_decision == rerun.input_window.opening_decision
    assert original.trades == rerun.trades
    assert original.trades[0].trading_date == start
    for invalid in (dataset.days[0].trading_date, dataset.days[-1].trading_date, date(2024, 1, 1)):
        with pytest.raises(MarketDataError):
            evaluate(dataset, BuyAndHoldStrategy(), RULES, scoring_start_date=invalid)


def test_official_api_locks_full_input_calendar_and_runs_only_last_month(tmp_path, monkeypatch, sign_in):
    monkeypatch.setenv('AGENTQUANT_DATA_ROOT', str(tmp_path / 'registry'))
    now = datetime(2025, 11, 15, tzinfo=UTC)
    dataset = load_dataset('synthetic-year-v1')
    dates = tuple(day.trading_date for day in dataset.days)
    scored = tuple(day for day in dates if day > months_before(dates[-1], 1))
    manifest = register_fixture('official-history-2025', 'official', dataset=dataset,
                                arrived_at=datetime(2025, 12, 31, 10, tzinfo=UTC))
    app = create_app(tmp_path / 'jobs.sqlite3', allow_demo=False, clock=lambda: now)
    with TestClient(app) as organizer, TestClient(app) as player:
        sign_in(organizer, 'history-organizer', 'organizer')
        sign_in(player, 'history-player')
        player.post('/api/v1/teams', json={'name': 'History team'}).raise_for_status()
        config = {
            'validation_deadline': '2025-11-28T12:00:00Z', 'official_ready_at': '2026-01-01T00:00:00Z',
            'daily_validation_limit': 10, 'quant_weight_bps': 7000, 'official_dataset_id': manifest.id,
            'official_first_date': scored[0].isoformat(), 'official_last_date': scored[-1].isoformat(),
            'official_trading_dates': [day.isoformat() for day in scored],
            'official_input_trading_dates': [day.isoformat() for day in dates],
            'official_last_decision_at': dataset.days[-1].decision_at.isoformat(),
            'report_deadline': '2026-01-01T00:00:00Z',
            'trading_rules': {**RULES.model_dump(mode='json'), 'version': 'history-v1'},
            'scoring_rules': DEMO_SCORING.model_copy(update={'version': 'history-score-v1'}).model_dump(mode='json'),
        }
        endpoint = '/api/v1/admin/competitions/track-2'
        assert organizer.put(endpoint, json={**config, 'official_input_trading_dates': config['official_trading_dates']}).status_code == 422
        organizer.put(endpoint, json=config).raise_for_status()
        submission = player.post('/api/v1/submissions', json={'name': 'Buy hold',
                    'source': {'kind': 'baseline', 'baseline_id': 'buy-and-hold'}}).raise_for_status().json()
        player.put('/api/v1/competitions/track-2/final-selection', json={'submission_id': submission['id'], 'revision': 0}).raise_for_status()
        now = datetime(2026, 1, 1, tzinfo=UTC)
        organizer.post(endpoint + '/freeze').raise_for_status()
        receipt = player.get('/api/v1/competitions/track-2/freeze-receipt').raise_for_status().json()
        assert receipt['scoring_start_date'] == scored[0].isoformat()
        batch = organizer.post('/api/v1/admin/official-runs').raise_for_status().json()
        run = batch['runs'][0]['run']
        assert run['scoring_start_date'] == scored[0].isoformat()
        assert run_once(app.state.jobs)
        path = f"/api/v1/admin/runs/{run['id']}"
        result = organizer.get(path + '/result').raise_for_status().json()
        assert result['input_window']['warmup_days'] == len(dates) - len(scored)
        assert [point['trading_date'] for point in result['equity']] == config['official_trading_dates']
        assert result['trades'][0]['trading_date'] == scored[0].isoformat()
        assert Decimal(result['metrics']['initial_cash']) == RULES.initial_cash
        replay = organizer.get(path + '/replay').raise_for_status().json()
        assert [day['trading_date'] for day in replay['days']] == config['official_trading_dates']
        assert 'INPUT_WINDOW' in organizer.get(path + '/trace').raise_for_status().text
