from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from agentquant.contracts import EvaluationResult
from agentquant.demo import CashStrategy, EXECUTION_RULES, FactorRankStrategy, load_dataset
from agentquant.evaluator import (
    Account, Dataset, EvaluationError, MarketDay, MarketRow, Rules, evaluate, match_orders,
)
from agentquant.sdk import Keep, Snapshot, Target, Weight


def target(asset_id: str, weight_bps: int = 10_000) -> Target:
    return Target(weights=(Weight(asset_id=asset_id, weight_bps=weight_bps),))


class ScriptedStrategy(CashStrategy):
    def __init__(self, *decisions) -> None:
        self.decisions = iter(decisions)
        self.snapshots: list[Snapshot] = []

    def on_day(self, snapshot: Snapshot):
        self.snapshots.append(snapshot)
        return next(self.decisions, Keep())


def dataset(*markets: list[dict]) -> Dataset:
    days = []
    for index, rows in enumerate(markets):
        trading_date = date(2026, 1, 5) + timedelta(days=index)
        days.append(MarketDay(
            trading_date=trading_date,
            decision_at=datetime.combine(trading_date, datetime.min.time()).replace(
                hour=16, tzinfo=timezone(timedelta(hours=8)),
            ),
            market=tuple(MarketRow.model_validate(row) for row in rows), factors=(),
        ))
    return Dataset(schema_version="2", id="hand-calculated", days=tuple(days))


def row(asset: str = "A", price: str = "10", **changes) -> dict:
    return {"asset_id": asset, "open": price, "close": price, **changes}


def rules(**changes) -> Rules:
    return Rules.model_validate({
        "version": "test-v1", "initial_cash": "100000.00", "fee_bps": 0, "lot_size": 100,
        **changes,
    })


def test_jump_at_open_clips_buy_including_commission() -> None:
    result = evaluate(dataset([row()], [row(price="10.20")]), ScriptedStrategy(target("A")), rules(fee_bps=2))
    assert result.trades[0].shares == 9800
    assert result.trades[0].fee == Decimal("19.99")
    assert result.accounts[-1].cash == Decimal("20.01")
    assert result.accounts[-1].positions[0].sellable_shares == 0
    assert result.rejections[0].requested_shares == 10000
    assert result.rejections[0].filled_shares == 9800
    assert result.rejections[0].reason == "INSUFFICIENT_CASH"


def test_same_open_sell_proceeds_are_available_on_the_following_day() -> None:
    market = [row("A"), row("B")]
    strategy = ScriptedStrategy(target("A"), target("B"), target("B"))
    result = evaluate(dataset(market, market, market, market), strategy, rules())
    assert [(trade.trading_date.day, trade.asset_id, trade.side, trade.shares) for trade in result.trades] == [
        (6, "A", "BUY", 10000), (7, "A", "SELL", 10000), (8, "B", "BUY", 10000),
    ]
    assert result.rejections[0].reason == "INSUFFICIENT_CASH"
    assert strategy.snapshots[1].positions[0].sellable_shares == 0
    assert result.accounts[2].cash == Decimal("100000")


@pytest.mark.parametrize(("changes", "reason"), [
    ({"suspended": True, "open": None, "close": None}, "SUSPENDED"),
    ({"limit_up": "10"}, "LIMIT_UP"),
    ({"buyable": False}, "BUY_BLOCKED"),
    ({"in_universe": False}, "OUTSIDE_UNIVERSE"),
    ({"open": None}, "INVALID_OPEN"),
])
def test_rejected_buy_expires_and_keep_does_not_retry(changes: dict, reason: str) -> None:
    strategy = ScriptedStrategy(target("A"), Keep())
    result = evaluate(dataset([row()], [row(**changes)], [row()]), strategy, rules())
    assert result.trades == ()
    assert len(result.rejections) == 1
    assert result.rejections[0].reason == reason
    assert result.metrics.final_equity == Decimal("100000")


def test_suspension_carries_last_mark_and_universe_exit_allows_sale() -> None:
    strategy = ScriptedStrategy(target("A", 5000), Target(weights=()), Target(weights=()))
    result = evaluate(dataset(
        [row()], [row()], [row(open=None, close=None, suspended=True)], [row(in_universe=False)],
    ), strategy, rules())
    assert result.accounts[2].positions[0].mark == Decimal("10")
    assert result.accounts[2].positions[0].sellable_shares == 5000
    assert result.rejections[0].reason == "SUSPENDED"
    assert result.trades[-1].side == "SELL"
    assert result.accounts[-1].positions == ()


def test_limit_down_rejects_sale() -> None:
    result = evaluate(dataset([row()], [row()], [row(price="9", limit_down="9")]),
                      ScriptedStrategy(target("A", 5000), Target(weights=())), rules())
    assert len(result.trades) == 1
    assert result.rejections[0].reason == "LIMIT_DOWN"
    assert result.metrics.final_equity == Decimal("95000")
    assert result.metrics.max_drawdown == Decimal("0.05")


def test_opening_volume_limits_partial_fill_and_charges_only_the_fill() -> None:
    result = evaluate(dataset([row()], [row(opening_volume=10000)]),
                      ScriptedStrategy(target("A", 5000)), rules(fee_bps=2, min_commission="5", max_participation_bps=1000))
    assert result.trades[0].shares == 1000
    assert result.trades[0].fee == Decimal("5")
    assert result.accounts[-1].cash == Decimal("89995")
    assert result.rejections[0].reason == "VOLUME_LIMIT"
    assert result.rejections[0].filled_shares == 1000


def test_slippage_commission_tax_and_transfer_reconcile() -> None:
    result = evaluate(dataset([row()], [row()], [row()]),
                      ScriptedStrategy(target("A", 5000), Target(weights=())),
                      rules(fee_bps=2, min_commission="5", sell_tax_bps=5, transfer_fee_bps=1, slippage_bps=10))
    buy, sell = result.trades
    assert (buy.price, buy.commission, buy.tax, buy.transfer_fee) == (
        Decimal("10.01"), Decimal("10.01"), Decimal("0"), Decimal("5.01"),
    )
    assert (sell.price, sell.commission, sell.tax, sell.transfer_fee) == (
        Decimal("9.99"), Decimal("9.99"), Decimal("24.98"), Decimal("5"),
    )
    assert result.metrics.total_fees == Decimal("54.99")
    assert result.metrics.final_equity == Decimal("99845.01")
    assert all(point.cash >= 0 and point.cash + point.market_value == point.equity for point in result.accounts)


@pytest.mark.parametrize("bad_market", [[row(close=None)], []])
def test_missing_price_or_held_asset_is_data_failure(bad_market: list[dict]) -> None:
    with pytest.raises(EvaluationError, match="缺少") as error:
        evaluate(dataset([row()], [row()], bad_market), ScriptedStrategy(target("A", 5000)), rules())
    assert error.value.code == "DATA_INVALID"


def test_missing_opening_volume_is_data_failure() -> None:
    with pytest.raises(EvaluationError) as error:
        evaluate(dataset([row()], [row()]), ScriptedStrategy(target("A")), rules(max_participation_bps=1000))
    assert error.value.code == "DATA_INVALID"


@pytest.mark.parametrize("decision", [
    {"action": "OTHER"},
    {"action": "TARGET", "weights": [{"asset_id": "A", "weight_bps": -1}]},
    Target(weights=(Weight(asset_id="A", weight_bps=6000), Weight(asset_id="A", weight_bps=6000))),
    target("UNKNOWN"),
])
def test_invalid_decision_has_a_strategy_error_code(decision) -> None:
    with pytest.raises(EvaluationError) as error:
        evaluate(dataset([row()], [row()]), ScriptedStrategy(decision), rules())
    assert error.value.code == "INVALID_DECISION"


def test_changed_future_inputs_leave_prior_records_identical() -> None:
    original = load_dataset("synthetic-execution-v1")
    changed = original.model_dump(mode="json")
    changed["days"][-1]["market"][0]["close"] = "99.00"
    changed["days"][-1]["market"][1] = row("A002", price="40", opening_volume=100000)
    class RecordingStrategy(FactorRankStrategy):
        def __init__(self) -> None:
            super().__init__()
            self.snapshots: list[Snapshot] = []

        def on_day(self, snapshot: Snapshot):
            self.snapshots.append(snapshot)
            return super().on_day(snapshot)

    strategy = RecordingStrategy()
    first = evaluate(original, strategy, EXECUTION_RULES)
    second = evaluate(Dataset.model_validate(changed), RecordingStrategy(), EXECUTION_RULES)
    assert first.decisions == second.decisions
    assert first.accounts[:-1] == second.accounts[:-1]
    assert first.equity[:-1] == second.equity[:-1]
    assert [trade for trade in first.trades if trade.trading_date < original.days[-1].trading_date] == [
        trade for trade in second.trades if trade.trading_date < original.days[-1].trading_date
    ]
    assert all(factor.asset_id != "A002" for factor in strategy.snapshots[0].factors)


def test_t_plus_one_and_odd_lot_liquidation_in_matching() -> None:
    day = dataset([row()], [row()]).days[1]
    account = Account(cash=Decimal("1000"), holdings={"A": 150})
    trades, rejections = [], []
    match_orders(day, {"A": -150}, account, rules(), {"A": 150}, trades, rejections)
    assert trades == []
    assert rejections[0].reason == "INSUFFICIENT_SELLABLE"
    match_orders(day, {"A": -150}, account, rules(), {}, trades, rejections)
    assert trades[0].shares == 150
    assert account.cash == Decimal("2500")
    assert account.holdings == {}


def test_old_result_json_remains_readable() -> None:
    payload = {
        "metrics": {"initial_cash": "100", "final_equity": "100", "net_return": "0",
                    "max_drawdown": "0", "total_fees": "0"},
        "equity": [{"trading_date": "2026-01-05", "equity": "100"}], "trades": [],
    }
    result = EvaluationResult.model_validate(payload)
    assert result.metadata is None
    assert result.accounts == result.rejections == result.decisions == ()


def test_execution_fixture_matches_hand_ledger_and_is_reproducible() -> None:
    data = load_dataset("synthetic-execution-v1")
    result = evaluate(data, FactorRankStrategy(), EXECUTION_RULES)
    assert [point.equity for point in result.equity] == [
        Decimal(value) for value in ("100000", "100095", "100095", "99190", "100241.30", "100934.20", "100934.20")
    ]
    assert result.metrics.total_fees == Decimal("75.80")
    assert result.model_dump_json() == evaluate(data, FactorRankStrategy(), EXECUTION_RULES).model_dump_json()
    assert len(result.metadata.dataset_sha256) == 64
    assert {item.reason for item in result.rejections} >= {
        "VOLUME_LIMIT", "SUSPENDED", "LIMIT_UP", "LIMIT_DOWN", "INSUFFICIENT_CASH",
    }
