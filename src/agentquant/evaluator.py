"""Deterministic daily replay for trusted strategies and versioned input snapshots."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, localcontext
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, TypeAdapter, ValidationError, model_validator

from .contracts import (
    AccountPoint, DecisionRecord, EquityPoint, EvaluationMetadata, EvaluationResult,
    Metrics, PlannedOrder, Rejection, Trade, ValuedPosition,
)
from .sdk import Contract, Decision, FactorValue, Position, Snapshot, Strategy, StrategyContext, Target

CENT = Decimal("0.01")
BASIS_POINTS = 10_000
PositivePrice = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]
decision_adapter = TypeAdapter(Decision)


class EvaluationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class MarketRow(Contract):
    asset_id: str
    open: PositivePrice | None = None
    close: PositivePrice | None = None
    buyable: bool = True
    sellable: bool = True
    in_universe: bool = True
    suspended: bool = False
    limit_up: PositivePrice | None = None
    limit_down: PositivePrice | None = None
    opening_volume: Annotated[int, Field(strict=True, ge=0)] | None = None

    @model_validator(mode="after")
    def check_limits(self) -> "MarketRow":
        if self.limit_up is not None and self.limit_down is not None and self.limit_down > self.limit_up:
            raise ValueError("limit_down must not exceed limit_up")
        return self


class TimedFactors(Contract):
    asset_id: str
    available_at: AwareDatetime
    values: dict[str, FactorValue]


class MarketDay(Contract):
    trading_date: date
    decision_at: AwareDatetime
    market: tuple[MarketRow, ...]
    factors: tuple[TimedFactors, ...]


class Dataset(Contract):
    schema_version: Literal["1", "2"]
    id: str
    days: Annotated[tuple[MarketDay, ...], Field(min_length=2)]

    @model_validator(mode="after")
    def check_rows(self) -> "Dataset":
        dates = [day.trading_date for day in self.days]
        if dates != sorted(set(dates)):
            raise ValueError("trading dates must be unique and in order")
        for day in self.days:
            market = [row.asset_id for row in day.market]
            factors = [row.asset_id for row in day.factors]
            if len(market) != len(set(market)):
                raise ValueError("market rows must have unique assets")
            if len(factors) != len(set(factors)) or not set(factors) <= set(market):
                raise ValueError("factor rows must have unique, known assets")
            if day.decision_at.date() != day.trading_date:
                raise ValueError("decision_at must belong to its trading date")
        return self


class Rules(Contract):
    version: str
    initial_cash: Annotated[Decimal, Field(gt=0, decimal_places=2, allow_inf_nan=False)]
    fee_bps: Annotated[int, Field(ge=0, lt=BASIS_POINTS)]
    lot_size: Annotated[int, Field(gt=0)]
    min_commission: Annotated[Decimal, Field(ge=0, decimal_places=2, allow_inf_nan=False)] = Decimal("0")
    sell_tax_bps: Annotated[int, Field(ge=0, lt=BASIS_POINTS)] = 0
    transfer_fee_bps: Annotated[int, Field(ge=0, lt=BASIS_POINTS)] = 0
    slippage_bps: Annotated[int, Field(ge=0, lt=BASIS_POINTS)] = 0
    max_participation_bps: Annotated[int, Field(ge=1, le=BASIS_POINTS)] | None = None
    execution_model: Literal["next_open_cash_reserved", "legacy_next_open_sequential"] = "next_open_cash_reserved"


@dataclass
class Account:
    cash: Decimal
    holdings: dict[str, int] = field(default_factory=dict)
    marks: dict[str, Decimal] = field(default_factory=dict)


def eligible(row: MarketRow) -> bool:
    return row.in_universe and row.buyable and not row.suspended


def evaluate(dataset: Dataset, strategy: Strategy, rules: Rules, seed: int = 0) -> EvaluationResult:
    # Fix arithmetic precision independently of the process calling the engine.
    with localcontext() as context:
        context.prec = 28
        context.rounding = ROUND_HALF_EVEN
        return replay(dataset, strategy, rules, seed)


def replay(dataset: Dataset, strategy: Strategy, rules: Rules, seed: int) -> EvaluationResult:
    account = Account(cash=rules.initial_cash)
    orders: dict[str, int] = {}
    equity: list[EquityPoint] = []
    trades: list[Trade] = []
    rejections: list[Rejection] = []
    accounts: list[AccountPoint] = []
    decisions: list[DecisionRecord] = []
    try:
        strategy.initialize(StrategyContext(seed=seed))
    except Exception as error:
        raise EvaluationError("STRATEGY_ERROR", "策略初始化失败") from error

    for index, day in enumerate(dataset.days):
        market = {row.asset_id: row for row in day.market}
        required = account.holdings.keys() | orders.keys()
        if not required <= market.keys():
            raise EvaluationError("DATA_INVALID", f"{day.trading_date} 缺少持仓或订单标的的行情")
        for row in day.market:
            if row.close is None and not row.suspended:
                raise EvaluationError("DATA_INVALID", f"{day.trading_date} {row.asset_id} 缺少有效收盘价")
            if row.close is not None:
                account.marks[row.asset_id] = row.close

        bought_today: dict[str, int] = {}
        match_orders(day, orders, account, rules, bought_today, trades, rejections)
        positions = tuple(
            ValuedPosition(
                asset_id=asset_id, shares=shares,
                sellable_shares=shares - bought_today.get(asset_id, 0),
                mark=account.marks[asset_id], market_value=money(account.marks[asset_id] * shares),
            )
            for asset_id, shares in sorted(account.holdings.items())
        )
        market_value = sum((position.market_value for position in positions), Decimal(0))
        nav = money(account.cash + market_value)
        equity.append(EquityPoint(trading_date=day.trading_date, equity=nav))
        accounts.append(AccountPoint(
            trading_date=day.trading_date, cash=account.cash,
            market_value=market_value, equity=nav, positions=positions,
        ))
        if index == len(dataset.days) - 1:
            break

        snapshot = Snapshot(
            trading_date=day.trading_date, decision_at=day.decision_at,
            factors=tuple(
                {"asset_id": row.asset_id, "values": dict(row.values)}
                for row in sorted(day.factors, key=lambda row: row.asset_id)
                if row.available_at <= day.decision_at
            ),
            eligible_assets=tuple(sorted(row.asset_id for row in day.market if eligible(row))),
            cash=account.cash,
            positions=tuple(Position(
                asset_id=position.asset_id, shares=position.shares,
                sellable_shares=position.sellable_shares,
            ) for position in positions),
        )
        try:
            output = strategy.on_day(snapshot)
        except Exception as error:
            raise EvaluationError("STRATEGY_ERROR", f"{day.trading_date} 策略执行失败") from error
        try:
            decision = decision_adapter.validate_python(output)
            orders = target_orders(decision, account.holdings, market, nav, rules.lot_size, account.marks)
        except (ValidationError, ValueError) as error:
            raise EvaluationError("INVALID_DECISION", f"{day.trading_date} 策略输出无效") from error
        decisions.append(DecisionRecord(
            trading_date=day.trading_date, decision=decision, snapshot=snapshot,
            orders=tuple(PlannedOrder(
                asset_id=asset_id, side="BUY" if quantity > 0 else "SELL", shares=abs(quantity),
            ) for asset_id, quantity in sorted(orders.items())),
        ))

    high = rules.initial_cash
    drawdown = Decimal(0)
    for point in equity:
        high = max(high, point.equity)
        drawdown = max(drawdown, (high - point.equity) / high)
    assumptions = [
        "日频人工行情，订单仅在下一交易日开盘模拟执行，剩余数量当次到期。",
        "涨停价开盘拒绝买入，跌停价开盘拒绝卖出，未模拟挂单队列与市场冲击。",
        "固定买入交易单位，卖出零股仅允许全仓卖出，数据需符合该交易单位规则。",
        "公司行动与退市结算尚未接入，本版输入须使用不含这些事件的样例。",
    ]
    if rules.max_participation_bps is None:
        assumptions.append("本规则未启用成交量上限，仅用于兼容旧人工样例。")
    else:
        assumptions.append("成交量上限采用人工样例的 opening_volume，未用全天成交量代替开盘成交量。")
    if rules.execution_model == "next_open_cash_reserved":
        assumptions.append("买单仅使用开盘前现金，本次开盘卖款从下一交易日可用于买入。")
    else:
        assumptions.append("旧样例按先卖后买顺序使用卖款，保留 demo-v1 的成交口径。")
    return EvaluationResult(
        metrics=Metrics(
            initial_cash=rules.initial_cash, final_equity=equity[-1].equity,
            net_return=equity[-1].equity / rules.initial_cash - 1, max_drawdown=drawdown,
            total_fees=money(sum((trade.fee for trade in trades), Decimal(0))),
        ),
        equity=tuple(equity), trades=tuple(trades), rejections=tuple(rejections),
        accounts=tuple(accounts), decisions=tuple(decisions),
        metadata=EvaluationMetadata(
            dataset_id=dataset.id, dataset_sha256=fingerprint(dataset),
            rules_version=rules.version, rules_sha256=fingerprint(rules), seed=seed,
            execution_model=rules.execution_model, parameters=rules.model_dump(mode="json"),
            assumptions=tuple(assumptions),
        ),
    )


def match_orders(
    day: MarketDay, orders: dict[str, int], account: Account, rules: Rules,
    bought_today: dict[str, int], trades: list[Trade], rejections: list[Rejection],
) -> None:
    market = {row.asset_id: row for row in day.market}
    buy_budget = account.cash
    for asset_id, quantity in sorted(orders.items(), key=lambda item: (item[1] > 0, item[0])):
        row = market[asset_id]
        side = "BUY" if quantity > 0 else "SELL"
        requested = abs(quantity)
        reason = blocked_reason(row, side)
        if reason:
            rejections.append(Rejection(
                trading_date=day.trading_date, asset_id=asset_id, side=side,
                requested_shares=requested, filled_shares=0, reason=reason,
            ))
            continue
        assert row.open is not None
        price = execution_price(row.open, side, rules)
        if ((row.limit_up is not None and price > row.limit_up)
                or (row.limit_down is not None and price < row.limit_down)):
            rejections.append(Rejection(
                trading_date=day.trading_date, asset_id=asset_id, side=side,
                requested_shares=requested, filled_shares=0, reason="SLIPPAGE_OUTSIDE_LIMIT",
            ))
            continue

        shares = requested
        reason = ""
        if rules.max_participation_bps is not None:
            if row.opening_volume is None:
                raise EvaluationError("DATA_INVALID", f"{day.trading_date} {asset_id} 缺少开盘成交量")
            capacity = row.opening_volume * rules.max_participation_bps // BASIS_POINTS
            if capacity < shares:
                shares = capacity
                reason = "VOLUME_LIMIT"
        if side == "BUY":
            budget = min(buy_budget, account.cash)
            if rules.execution_model == "legacy_next_open_sequential":
                budget = account.cash
            rounded = shares // rules.lot_size * rules.lot_size
            affordable = affordable_shares(shares, price, budget, rules)
            if affordable < rounded:
                reason = "INSUFFICIENT_CASH"
            elif rounded < shares:
                reason = "LOT_SIZE"
            shares = affordable
        else:
            available = account.holdings.get(asset_id, 0) - bought_today.get(asset_id, 0)
            if shares > available:
                shares = available
                reason = "INSUFFICIENT_SELLABLE"
            if shares != available:
                rounded = shares // rules.lot_size * rules.lot_size
                if rounded != shares:
                    reason = "LOT_SIZE"
                shares = rounded

        if shares:
            amount = money(price * shares)
            commission, tax, transfer = transaction_cost(amount, side, rules)
            fee = commission + tax + transfer
            if side == "SELL" and account.cash + amount < fee:
                shares = 0
                reason = "INSUFFICIENT_CASH"
            else:
                account.cash += (amount if side == "SELL" else -amount) - fee
                current = account.holdings.get(asset_id, 0) + (shares if side == "BUY" else -shares)
                if current:
                    account.holdings[asset_id] = current
                else:
                    account.holdings.pop(asset_id, None)
                if side == "BUY":
                    bought_today[asset_id] = bought_today.get(asset_id, 0) + shares
                    buy_budget -= amount + fee
                trades.append(Trade(
                    trading_date=day.trading_date, asset_id=asset_id, side=side,
                    shares=shares, price=price, reference_price=row.open,
                    fee=fee, commission=commission, tax=tax, transfer_fee=transfer,
                ))
        if shares < requested:
            rejections.append(Rejection(
                trading_date=day.trading_date, asset_id=asset_id, side=side,
                requested_shares=requested, filled_shares=shares, reason=reason,
            ))


def blocked_reason(row: MarketRow, side: str) -> str:
    if row.suspended:
        return "SUSPENDED"
    if row.open is None:
        return "INVALID_OPEN"
    if side == "BUY":
        if not row.in_universe:
            return "OUTSIDE_UNIVERSE"
        if row.limit_up is not None and row.open >= row.limit_up:
            return "LIMIT_UP"
        if not row.buyable:
            return "BUY_BLOCKED"
    else:
        if row.limit_down is not None and row.open <= row.limit_down:
            return "LIMIT_DOWN"
        if not row.sellable:
            return "SELL_BLOCKED"
    return ""


def target_orders(
    decision: Decision, holdings: dict[str, int], market: dict[str, MarketRow], nav: Decimal,
    lot_size: int, marks: dict[str, Decimal] | None = None,
) -> dict[str, int]:
    if not isinstance(decision, Target):
        return {}
    weights = {weight.asset_id: weight.weight_bps for weight in decision.weights}
    if len(weights) != len(decision.weights) or sum(weights.values()) > BASIS_POINTS:
        raise ValueError("duplicate assets or total weight above 10,000 bps")
    if any(asset not in market or not eligible(market[asset]) for asset in weights):
        raise ValueError("target assets must be in the eligible universe")
    targets: dict[str, int] = {}
    for asset, weight in weights.items():
        mark = marks.get(asset) if marks is not None else market[asset].close
        if mark is None:
            raise ValueError("target asset has no valid mark")
        targets[asset] = int(nav * weight / BASIS_POINTS // (mark * lot_size)) * lot_size
    return {
        asset: targets.get(asset, 0) - holdings.get(asset, 0)
        for asset in sorted(targets.keys() | holdings.keys())
        if targets.get(asset, 0) != holdings.get(asset, 0)
    }


def affordable_shares(quantity: int, price: Decimal, cash: Decimal, rules: Rules) -> int:
    low, high = 0, quantity // rules.lot_size
    while low < high:
        mid = (low + high + 1) // 2
        amount = money(price * mid * rules.lot_size)
        if amount + sum(transaction_cost(amount, "BUY", rules)) <= cash:
            low = mid
        else:
            high = mid - 1
    return low * rules.lot_size


def transaction_cost(amount: Decimal, side: str, rules: Rules) -> tuple[Decimal, Decimal, Decimal]:
    commission = max(rules.min_commission, money(amount * rules.fee_bps / BASIS_POINTS))
    tax = money(amount * rules.sell_tax_bps / BASIS_POINTS) if side == "SELL" else Decimal("0.00")
    transfer = money(amount * rules.transfer_fee_bps / BASIS_POINTS)
    return commission, tax, transfer


def execution_price(reference: Decimal, side: str, rules: Rules) -> Decimal:
    if rules.slippage_bps == 0:
        return reference
    direction = 1 if side == "BUY" else -1
    price = reference * (1 + Decimal(direction * rules.slippage_bps) / BASIS_POINTS)
    rounding = ROUND_CEILING if side == "BUY" else ROUND_FLOOR
    return max(CENT, price.quantize(CENT, rounding=rounding))


def fingerprint(value: Contract) -> str:
    encoded = json.dumps(value.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def money(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)
