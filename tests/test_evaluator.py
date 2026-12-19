from decimal import Decimal

import pytest

from agentquant.demo import RULES, load_dataset
from agentquant.evaluator import Dataset, MarketDataError, StrategyDecisionError, evaluate, execute_order
from agentquant.trading_rules import Rules
from agentquant.sdk import Keep, StrategyContext, Target, Weight


class ScheduledStrategy:
    def __init__(self, *targets: int | None) -> None:
        self.targets = iter(targets)
        self.snapshots = []

    def initialize(self, context: StrategyContext) -> None:
        pass

    def on_day(self, snapshot):
        self.snapshots.append(snapshot)
        weight = next(self.targets, None)
        if weight is None:
            return Keep()
        weights = (Weight(asset_id="A001", weight_bps=weight),) if weight else ()
        return Target(weights=weights)


def sample() -> dict:
    return load_dataset("synthetic-v1").model_dump(mode="json")


def test_outside_universe_holding_can_be_reduced_without_reopening() -> None:
    source = sample()
    for day in source["days"][1:]:
        day["market"][0]["in_universe"] = False
    source["days"][1]["market"][0]["in_universe"] = True
    strategy = ScheduledStrategy(5000, None, 2500)
    result = evaluate(Dataset.model_validate(source), strategy, RULES)
    assert [trade.side for trade in result.trades] == ["BUY", "SELL"]
    assert result.accounts[-1].positions[0].shares == 2400
    assert "A001" not in strategy.snapshots[2].eligible_assets
    with pytest.raises(StrategyDecisionError):
        evaluate(Dataset.model_validate(source), ScheduledStrategy(5000, None, 7500), RULES)


def test_corporate_action_cancels_order_and_adjusts_suspended_position() -> None:
    source = sample()
    day = source["days"][2]
    day["market"][0].update(open=None, close=None, suspended=True)
    day["actions"] = [{
        "asset_id": "A001", "cash_per_share": "0.10", "share_multiplier": "2", "adjusted_mark": "5.10",
    }]
    result = evaluate(Dataset.model_validate(source), ScheduledStrategy(5000, 0), RULES)
    assert len(result.trades) == 1
    assert result.order_shortfalls[0].reason == "CORPORATE_ACTION"
    assert result.accounts[2].cash == Decimal("49489.80")
    assert result.accounts[2].positions[0].shares == 10_000
    assert result.equity[2].equity == Decimal("100489.80")


@pytest.mark.parametrize("updates, reason", [
    ({"open": None}, "OPEN_UNAVAILABLE"),
    ({"upper_limit": "10.20"}, "PRICE_LIMIT"),
    ({"suspended": True}, "SUSPENDED"),
    ({"in_universe": False}, "OUTSIDE_UNIVERSE"),
])
def test_skipped_orders_have_reason_and_expire(updates: dict, reason: str) -> None:
    source = sample()
    source["days"][1]["market"][0].update(updates)
    result = evaluate(Dataset.model_validate(source), ScheduledStrategy(5000), RULES)
    assert not result.trades
    assert [item.reason for item in result.order_shortfalls] == [reason]


def test_held_mark_missing_on_active_day_is_data_error() -> None:
    source = sample()
    source["days"][2]["market"][0].update(close=None)
    with pytest.raises(MarketDataError, match="valuation"):
        evaluate(Dataset.model_validate(source), ScheduledStrategy(5000), RULES)


def test_snapshot_uses_factor_allowlist_and_records_accounts() -> None:
    source = sample()
    source["factor_columns"] = ["f001"]
    source["days"][0]["factors"][0]["values"]["future_label"] = 1
    strategy = ScheduledStrategy(5000)
    result = evaluate(Dataset.model_validate(source), strategy, RULES)
    assert strategy.snapshots[0].factors[0].values == {"f001": 0.8}
    assert len(result.decisions) == 3
    assert result.accounts[1].positions[0].sellable_shares == 0
    assert result.accounts[2].positions[0].sellable_shares == 5000


def test_fee_schedule_is_selected_on_execution_date() -> None:
    rules = Rules.model_validate({
        **RULES.model_dump(), "cost_schedule": [
            {"effective_date": "2026-01-07", "fee_bps": 15, "sell_fee_bps": 5},
        ],
    })
    result = evaluate(load_dataset("synthetic-v1"), ScheduledStrategy(5000, 0), rules)
    assert result.trades[0].fee == Decimal("10.20")
    assert result.trades[1].fee == Decimal("26.00")


def test_money_precision_controls_fee_rounding() -> None:
    rules = Rules.model_validate({**RULES.model_dump(), "money_decimals": 3, "rounding": "ROUND_DOWN"})
    assert rules.money(Decimal("0.0009")) == Decimal("0.000")


@pytest.mark.parametrize("sellable, allow_odd, filled, reason", [
    (None, True, 250, "INSUFFICIENT_SHARES"),
    (150, True, 150, "INSUFFICIENT_SHARES"),
    (150, False, 100, "LOT_SIZE"),
    (50, False, 0, "LOT_SIZE"),
    (0, True, 0, "INSUFFICIENT_SHARES"),
])
def test_sell_capacity_limits_available_shares_before_lot_rounding(sellable, allow_odd, filled, reason):
    day = load_dataset("synthetic-v1").days[1]
    rules = RULES.model_copy(update={"allow_odd_lot_sale": allow_odd})
    trade, missed, actual_reason = execute_order(
        day.trading_date, day.market[0], -300, Decimal(0), 250, rules, sellable=sellable,
    )
    assert (trade.shares if trade else 0) == filled
    assert missed == filled - 300
    assert actual_reason == reason
