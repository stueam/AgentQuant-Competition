import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentquant.api import create_app
from agentquant.contracts import EvaluationResult
from agentquant.evaluator import CorporateLedger, Dataset, MarketDay, MarketRow, StrategyDecisionError, evaluate
from agentquant.financing import MarginAccount
from agentquant.sdk import Keep, Target, Weight
from agentquant.trading_rules import Rules
from agentquant.worker import run_once
from test_evaluator import ScheduledStrategy


def row(price="10", **updates):
    return {"asset_id": "A001", "open": price, "close": price, **updates}


def dataset(*rows, dates=None):
    days = []
    for index, quote in enumerate(rows):
        current = dates[index] if dates else date(2026, 1, 5) + timedelta(days=index)
        days.append(MarketDay(trading_date=current, decision_at=datetime.combine(current, datetime.min.time()).replace(hour=16, tzinfo=UTC),
                              market=(MarketRow.model_validate(quote),), factors=()))
    return Dataset(schema_version="1", id="margin-fixture", days=tuple(days))


def rules(**changes):
    return Rules.model_validate({"version": "margin-v1", "initial_cash": "100000.00", "fee_bps": 0,
        "lot_size": 100, "financing_enabled": True, "max_weight_bps": 15000,
        "execution_model": "margin_next_open", **changes})


def test_borrow_repay_and_auditable_daily_account():
    strategy = ScheduledStrategy(15000, 0)
    result = evaluate(dataset(row(), row(), row()), strategy, rules())
    assert [trade.shares for trade in result.trades] == [15000, 15000]
    assert result.accounts[1].loan_principal == 50000
    assert result.metrics.total_interest == Decimal("10.96")
    assert result.metrics.final_equity == Decimal("99989.04")
    assert result.metrics.final_debt == 0
    assert strategy.snapshots[1].loan_principal == 50000
    assert strategy.snapshots[1].equity == Decimal("99989.04")
    debt = interest = Decimal(0)
    for account in result.accounts:
        for event in result.financing:
            if event.trading_date == account.trading_date:
                debt += event.principal_delta
                interest += event.interest_delta
        assert account.loan_principal == debt
        assert account.interest_due == interest
        assert account.total_assets - debt - interest == account.equity
        assert account.cash >= 0
    assert EvaluationResult.model_validate_json(result.model_dump_json()) == result


def test_non_trading_days_count_interest_without_compounding():
    source = dataset(row(), row(), row(), dates=(date(2026, 1, 8), date(2026, 1, 9), date(2026, 1, 19)))
    result = evaluate(source, ScheduledStrategy(15000, 0), rules())
    assert result.metrics.total_interest == Decimal("109.59")
    assert result.metrics.final_equity == Decimal("99890.41")


def test_fees_slippage_and_order_capacity_share_existing_matcher():
    result = evaluate(dataset(row(), row()), ScheduledStrategy(15000), rules(fee_bps=2, min_commission=5, slippage_bps=10))
    account = result.accounts[-1]
    assert account.market_value <= (account.equity + account.total_interest) * Decimal("1.5")
    assert result.trades[0].shares < 15000
    assert result.order_shortfalls[0].reason == "LEVERAGE_LIMIT"
    capped = evaluate(dataset(row(), row(opening_volume=10000)), ScheduledStrategy(15000), rules(max_participation_bps=1000))
    assert capped.trades[0].shares == 1000
    assert capped.metrics.final_debt == 0
    assert capped.order_shortfalls[0].reason == "VOLUME_LIMIT"


def test_passive_excess_is_not_an_immediate_force_sale():
    result = evaluate(dataset(row(), row(), row("9"), row("9")), ScheduledStrategy(15000), rules(annual_interest_rate=0))
    assert len(result.trades) == 1
    assert result.accounts[-1].market_value > result.accounts[-1].equity * Decimal("1.5")
    assert result.accounts[-1].risk_status == "NORMAL"


def test_warning_then_close_trigger_next_open_force_includes_costs():
    source = dataset(row(), row(close="8"), row("8", close="7.3"), row("7.3"))
    result = evaluate(source, ScheduledStrategy(15000), rules(sell_tax_bps=5))
    assert result.accounts[1].risk_status == "WARNING"
    assert result.accounts[2].risk_status == "FORCED_LIQUIDATION"
    assert result.trades[-1].trading_date == source.days[-1].trading_date
    assert result.trades[-1].source == "RISK_CONTROL"
    final = result.accounts[-1]
    assert final.market_value <= final.equity * Decimal("1.5")
    assert final.risk_status == "NORMAL"


def test_force_latch_survives_limit_down_suspension_and_price_recovery():
    source = dataset(row(), row(close="7.3"), row("7.3", lower_limit="7.3"),
                     row(open=None, close=None, suspended=True), row("8"))
    result = evaluate(source, ScheduledStrategy(15000), rules())
    assert [item.reason for item in result.order_shortfalls] == ["PRICE_LIMIT", "SUSPENDED"]
    assert all(item.source == "RISK_CONTROL" for item in result.order_shortfalls)
    assert result.accounts[3].risk_status == "FORCED_LIQUIDATION"
    assert result.trades[-1].source == "RISK_CONTROL"


def test_partial_force_repeats_each_day_and_respects_capacity():
    source = dataset(row(opening_volume=1000000), row(close="7.3", opening_volume=1000000),
                     *[row("7.3", opening_volume=1000) for _ in range(4)])
    result = evaluate(source, ScheduledStrategy(15000), rules(max_participation_bps=1000))
    forced = [trade for trade in result.trades if trade.source == "RISK_CONTROL"]
    assert len(forced) == 4 and all(trade.shares == 100 for trade in forced)
    assert result.accounts[-1].risk_status == "FORCED_LIQUIDATION"


def test_gap_insolvency_keeps_debt_negative_return_and_no_more_strategy_calls():
    strategy = ScheduledStrategy(15000, 15000, 15000)
    result = evaluate(dataset(row(), row(), row("2"), row("3")), strategy, rules(annual_interest_rate=0))
    assert len(strategy.snapshots) == 2
    assert len(result.trades) == 2
    assert result.trades[-1].source == "RISK_CONTROL"
    assert result.metrics.bankrupt
    assert result.metrics.final_equity == -20000
    assert result.metrics.final_debt == 20000
    assert result.metrics.net_return == Decimal("-1.2")
    assert result.metrics.max_drawdown == Decimal("1.2")
    assert result.accounts[-1].risk_status == "DEFAULTED"


def test_bankrupt_unsold_holdings_are_not_assumed_to_have_liquidated():
    result = evaluate(dataset(row(), row(close="2"), row("2", lower_limit="2")), ScheduledStrategy(15000), rules())
    assert result.metrics.bankrupt and result.metrics.final_equity < 0
    assert result.accounts[-1].positions[0].shares == 15000
    assert result.accounts[-1].risk_status == "BANKRUPT"


def test_future_close_cannot_influence_open_buying_or_borrowing():
    first = evaluate(dataset(row(), row(), row("8")), ScheduledStrategy(15000, 15000), rules())
    second = evaluate(dataset(row(), row(), row("8", close="2")), ScheduledStrategy(15000, 15000), rules())
    assert first.trades == second.trades
    assert first.order_shortfalls == second.order_shortfalls
    assert first.accounts[:-1] == second.accounts[:-1]
    assert [event for event in first.financing if event.kind != "RISK_STATUS"] == [
        event for event in second.financing if event.kind != "RISK_STATUS"]


@pytest.mark.parametrize(("assets", "expected"), [(125000, "NORMAL"), (124999, "WARNING"), (111112, "WARNING"), (111111, "FORCED_LIQUIDATION")])
def test_exact_thresholds(assets, expected):
    account = MarginAccount(Decimal(0), {"A001": 1}, {}, CorporateLedger(), rules(), loan_principal=Decimal(50000))
    account.risk(date(2026, 1, 1), {"A001": Decimal(assets)})
    assert account.risk_status == expected


def test_cash_mode_rejects_excess_and_financing_configuration_is_validated():
    with pytest.raises(StrategyDecisionError):
        evaluate(dataset(row(), row()), ScheduledStrategy(15000), rules(financing_enabled=False, execution_model="next_open_sequential", max_weight_bps=10000))
    with pytest.raises(ValidationError):
        rules(warning_equity_ratio="0.5")
    with pytest.raises(ValidationError):
        rules(execution_model="next_open_sequential")


def test_main_configuration_auth_worker_rule_snapshot_and_trace(tmp_path, sign_in, monkeypatch):
    from agentquant import demo
    class LeveragedStrategy(ScheduledStrategy):
        def __init__(self):
            super().__init__(15000)
    monkeypatch.setitem(demo.BASELINES, 'buy-and-hold', LeveragedStrategy)
    now = datetime(2026, 11, 26, 12, tzinfo=UTC)
    app = create_app(tmp_path / 'main-margin.sqlite3', allow_demo=False, clock=lambda: now)
    with TestClient(app) as organizer, TestClient(app) as participant:
        sign_in(organizer, 'margin-admin', 'organizer')
        sign_in(participant, 'margin-player')
        participant.post('/api/v1/teams', json={'name': '融资测试'}).raise_for_status()
        body = {'validation_deadline': (now+timedelta(days=1)).isoformat(),
            'official_ready_at': (now+timedelta(days=2)).isoformat(), 'daily_validation_limit': 10,
            'quant_weight_bps': 7000, 'official_dataset_id': 'synthetic-official-v1',
            'trading_rules': rules().model_dump(mode='json')}
        endpoint = '/api/v1/admin/competitions/track-2'
        assert participant.put(endpoint, json=body).status_code == 403
        organizer.put(endpoint, json=body).raise_for_status()
        assert organizer.put(endpoint, json=body).status_code == 409
        submission = participant.post('/api/v1/submissions', json={'name': '融资持有',
            'source': {'kind': 'baseline', 'baseline_id': 'buy-and-hold'}}).raise_for_status().json()
        run = participant.post('/api/v1/runs', json={'submission_id': submission['id'], 'dataset_id': 'synthetic-v1'},
            headers={'Idempotency-Key': 'main-financing'}).raise_for_status().json()
        assert run['rules_version'] == 'margin-v1'
        assert run_once(app.state.jobs)
        result = participant.get(f"/api/v1/runs/{run['id']}/result").raise_for_status().json()
        assert Decimal(result['metrics']['total_interest']) > 0
        assert result['accounts'][1]['financing_enabled']
        trace = participant.get(f"/api/v1/runs/{run['id']}/trace").raise_for_status().text
        records = [json.loads(line) for line in trace.splitlines()]
        assert any(event['type'] == 'FINANCING' and event['kind'] == 'BORROW' for event in records)
