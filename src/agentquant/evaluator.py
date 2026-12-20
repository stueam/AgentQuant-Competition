"""Replay daily market data against an isolated or trusted strategy adapter."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import AwareDatetime, Field, TypeAdapter, model_validator

from .actions import CorporateAction
from .contracts import (
    AccountAdjustment, AccountDay, DecisionDay, EquityPoint, EvaluationResult, EvaluationWindow, Metrics, OrderShortfall,
    ShortfallReason, Trade, ValuedPosition,
)
from .sdk import Contract, Decision, FactorValue, Position, Snapshot, Strategy, StrategyContext, Target
from .trading_rules import BASIS_POINTS, Rules, TradingCosts

if TYPE_CHECKING:
    from .financing import MarginAccount

Price = Annotated[Decimal, Field(gt=0)]
decision_adapter = TypeAdapter(Decision)


class MarketDataError(ValueError):
    """Published market data cannot support the requested account replay."""


class StrategyDecisionError(ValueError):
    """A strategy returned a decision that cannot be applied."""


class AccountAction(Contract):
    """Effective per-share cash and share changes from the validated data feed."""

    asset_id: str
    cash_per_share: Annotated[Decimal, Field(ge=0)] = Decimal(0)
    share_multiplier: Annotated[Decimal, Field(ge=0)] = Decimal(1)
    fractional_cash_price: Price | None = None
    adjusted_mark: Price | None = None


class MarketRow(Contract):
    asset_id: str
    open: Price | None
    close: Price | None
    buyable: bool = True
    sellable: bool = True
    in_universe: bool = True
    suspended: bool = False
    upper_limit: Price | None = None
    lower_limit: Price | None = None
    lot_size: Annotated[int, Field(gt=0)] | None = None
    opening_volume: Annotated[int, Field(strict=True, ge=0)] | None = None

    @model_validator(mode="after")
    def check_limits(self) -> "MarketRow":
        if self.upper_limit is not None and self.lower_limit is not None and self.lower_limit > self.upper_limit:
            raise ValueError("lower_limit must not exceed upper_limit")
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
    actions: tuple[AccountAction, ...] = ()

    def check_assets(self) -> None:
        market = {row.asset_id for row in self.market}
        factors = {row.asset_id for row in self.factors}
        actions = {row.asset_id for row in self.actions}
        if len(market) != len(self.market):
            raise ValueError("market rows must have unique assets")
        if len(factors) != len(self.factors) or not factors <= market:
            raise ValueError("factor rows must have unique, known assets")
        if len(actions) != len(self.actions):
            raise ValueError("account actions must have unique assets")


class Dataset(Contract):
    schema_version: Literal["1", "3"]
    id: str
    days: Annotated[tuple[MarketDay, ...], Field(min_length=2)]
    factor_columns: frozenset[str] | None = None
    corporate_actions: tuple[CorporateAction, ...] = ()

    @model_validator(mode="after")
    def check_rows(self) -> "Dataset":
        dates = [day.trading_date for day in self.days]
        clocks = [day.decision_at for day in self.days]
        if dates != sorted(set(dates)):
            raise ValueError("trading dates must be unique and in order")
        if clocks != sorted(set(clocks)):
            raise ValueError("decision times must be unique and in order")
        for day in self.days:
            day.check_assets()
        if self.corporate_actions and self.schema_version != "3":
            raise ValueError("normalized corporate actions require schema_version 3")
        if self.schema_version == "3" and any(day.actions for day in self.days):
            raise ValueError("schema_version 3 uses corporate_actions instead of per-day actions")
        ids = [event.id for event in self.corporate_actions]
        if len(ids) != len(set(ids)):
            raise ValueError("corporate action IDs must be unique")
        # Replay starts from cash, so on the first session there is no prior entitlement.
        previous = {dates[0]: None, **dict(zip(dates[1:], dates[:-1]))}
        for event in self.corporate_actions:
            if event.effective_date not in previous:
                raise ValueError("effective_date must be an included trading date")
            prior = previous[event.effective_date]
            if prior is not None and event.kind != "cash_settlement" and event.record_date != prior:
                raise ValueError("record_date must be the preceding included trading date")
        return self


@dataclass
class CorporateLedger:
    receivables: dict[str, tuple[str, Decimal, date]] = field(default_factory=dict)
    locked: dict[str, tuple[int, date]] = field(default_factory=dict)
    settled: set[str] = field(default_factory=set)
    adjustments: list[AccountAdjustment] = field(default_factory=list)

    def locked_shares(self, asset: str) -> int:
        return self.locked.get(asset, (0, None))[0]

    def apply(
        self, day: MarketDay, events: list[CorporateAction], holdings: dict[str, int],
        marks: dict[str, Decimal], orders: dict[str, int], shortfalls: list[OrderShortfall], rules: Rules,
    ) -> Decimal:
        current = day.trading_date
        previously_locked = set(self.locked)
        self.locked = {asset: entry for asset, entry in self.locked.items() if entry[1] > current}
        entitlements = holdings.copy()
        changed_shares: set[str] = set()
        precedence = {"cash_dividend": 0, "share_change": 1, "cash_settlement": 2}
        for event in sorted(events, key=lambda event: (precedence[event.kind], event.asset_id, event.id)):
            asset = event.asset_id
            self._check_entitlement(event, previously_locked)
            if asset in orders:
                shortfalls.append(shortfall(day, asset, orders.pop(asset), "CORPORATE_ACTION"))
            shares = entitlements.get(asset, 0)
            if event.kind == "cash_settlement":
                shares = holdings.pop(asset, 0)
                self.locked.pop(asset, None)
                marks.pop(asset, None)
                self.settled.add(asset)
            if not shares:
                continue
            if event.kind == "share_change":
                self._change_shares(event, current, shares, changed_shares, holdings, marks)
                continue
            self._record_cash(event, current, shares, marks, rules)
        return self._collect_payments(current)

    def _check_entitlement(self, event: CorporateAction, previously_locked: set[str]) -> None:
        asset = event.asset_id
        if asset in self.settled:
            raise MarketDataError(f"{event.id}: action on an already settled security")
        if event.kind != "cash_settlement" and asset in previously_locked:
            raise MarketDataError(f"{event.id}: overlapping entitlement on pending shares")

    def _change_shares(
        self, event: CorporateAction, current: date, shares: int, changed_shares: set[str],
        holdings: dict[str, int], marks: dict[str, Decimal],
    ) -> None:
        asset = event.asset_id
        if asset in changed_shares:
            raise MarketDataError(f"{event.id}: overlapping share changes")
        changed_shares.add(asset)
        delta = Decimal(shares) * (event.share_multiplier - 1)
        if delta != delta.to_integral_value():
            raise MarketDataError(f"{event.id}: fractional shares require a settlement rule")
        quantity = int(delta)
        holdings[asset] += quantity
        marks[asset] /= event.share_multiplier
        tradable = event.tradable_date or current
        if quantity > 0 and tradable > current:
            self.locked[asset] = (quantity, tradable)
        self.adjustments.append(AccountAdjustment(
            trading_date=current, action_id=event.id, asset_id=asset,
            kind="SHARE_CHANGE", shares_delta=quantity,
        ))

    def _record_cash(
        self, event: CorporateAction, current: date, shares: int, marks: dict[str, Decimal], rules: Rules,
    ) -> None:
        asset = event.asset_id
        net = event.cash_per_share if event.net_cash_per_share is None else event.net_cash_per_share
        if event.kind == "cash_dividend":
            marks[asset] -= event.cash_per_share
            if marks[asset] <= 0:
                raise MarketDataError(f"{event.id}: invalid ex-dividend valuation mark")
        amount = rules.money(shares * net)
        self.receivables[event.id] = (asset, amount, event.payment_date or current)
        self.adjustments.append(AccountAdjustment(
            trading_date=current, action_id=event.id, asset_id=asset,
            kind="DIVIDEND" if event.kind == "cash_dividend" else "CASH_SETTLEMENT",
            receivable_delta=amount, tax=rules.money(shares * event.cash_per_share) - amount,
            shares_delta=-shares if event.kind == "cash_settlement" else 0,
        ))

    def _collect_payments(self, current: date) -> Decimal:
        paid = Decimal(0)
        for action_id, (asset, amount, payable) in self.receivables.copy().items():
            if payable <= current:
                paid += amount
                del self.receivables[action_id]
                self.adjustments.append(AccountAdjustment(
                    trading_date=current, action_id=action_id, asset_id=asset,
                    kind="PAYMENT", cash_delta=amount, receivable_delta=-amount,
                ))
        return paid


@dataclass
class _Portfolio:
    rules: Rules
    margin: "MarginAccount" = field(init=False)
    pending: Decision | None = None
    holdings: dict[str, int] = field(default_factory=dict)
    marks: dict[str, Decimal] = field(default_factory=dict)
    orders: dict[str, int] = field(default_factory=dict)
    trades: list[Trade] = field(default_factory=list)
    shortfalls: list[OrderShortfall] = field(default_factory=list)
    ledger: CorporateLedger = field(default_factory=CorporateLedger)

    def __post_init__(self) -> None:
        from .financing import MarginAccount
        self.margin = MarginAccount(
            self.rules.money(self.rules.initial_cash), self.holdings, self.marks, self.ledger, self.rules,
        )

    def open_session(
        self, day: MarketDay, market: dict[str, MarketRow], events: list[CorporateAction], previous: date | None,
    ) -> None:
        rules = self.rules
        self.margin.phase = "OPEN"
        if rules.financing_enabled and previous is not None:
            self.margin.accrue(day.trading_date, (day.trading_date - previous).days - 1)
        self.margin.cash += self.ledger.apply(day, events, self.holdings, self.marks, self.orders, self.shortfalls, rules)
        for asset in self.ledger.settled & market.keys():
            row = market[asset]
            if row.in_universe or row.buyable or row.sellable:
                raise MarketDataError(f"{day.trading_date}: settled security {asset} is still marked tradable")
        for action in day.actions:
            self._apply_legacy_action(day, action, rules)

    def _apply_legacy_action(self, day: MarketDay, action: AccountAction, rules: Rules) -> None:
        asset = action.asset_id
        quantity = self.orders.get(asset, 0)
        if quantity and (action.share_multiplier != 1 or action.adjusted_mark is not None):
            self.shortfalls.append(shortfall(day, asset, self.orders.pop(asset), "CORPORATE_ACTION"))
        shares = self.holdings.get(asset, 0)
        new_shares = Decimal(shares) * action.share_multiplier
        remainder = new_shares % 1
        if remainder and action.fractional_cash_price is None:
            raise MarketDataError(f"{day.trading_date}: missing fractional settlement price for {asset}")
        change = rules.money(shares * action.cash_per_share + remainder * (action.fractional_cash_price or 0))
        self.margin.cash += change
        if shares and (change or int(new_shares) != shares):
            self.ledger.adjustments.append(AccountAdjustment(
                trading_date=day.trading_date, action_id=f"{day.trading_date}:{asset}", asset_id=asset,
                kind="LEGACY_ACTION", cash_delta=change, shares_delta=int(new_shares) - shares,
            ))
        if int(new_shares):
            self.holdings[asset] = int(new_shares)
            if action.adjusted_mark is not None:
                self.marks[asset] = action.adjusted_mark
            elif action.share_multiplier != 1:
                self.marks.pop(asset, None)
        else:
            self.holdings.pop(asset, None)
            self.marks.pop(asset, None)

    def execute_orders(self, day: MarketDay, market: dict[str, MarketRow], rules: Rules) -> dict[str, int]:
        if rules.financing_enabled:
            return self.margin.session(
                day, self.orders, self.trades, self.shortfalls,
                self.pending.financing if self.pending else None,
                self.pending.financing_mode if self.pending else None,
            )
        return self._execute_cash_orders(day, market, rules)

    def _execute_cash_orders(self, day: MarketDay, market: dict[str, MarketRow], rules: Rules) -> dict[str, int]:
        bought_today: dict[str, int] = {}
        opening_cash = self.margin.cash
        for asset, quantity in sorted(self.orders.items(), key=lambda item: (item[1] > 0, item[0])):
            row = market.get(asset)
            if row is None:
                self.shortfalls.append(shortfall(day, asset, quantity, "OPEN_UNAVAILABLE"))
                continue
            budget = min(opening_cash, self.margin.cash) if quantity > 0 and rules.execution_model == "next_open_cash_reserved" else self.margin.cash
            held = self.holdings.get(asset, 0)
            sellable = held - self.ledger.locked_shares(asset)
            trade, missed, reason = execute_order(day.trading_date, row, quantity, budget, held, rules, sellable=sellable)
            if missed:
                self.shortfalls.append(shortfall(day, asset, missed, reason))
            if trade is None:
                continue
            cash_change = self._book_trade(trade, rules)
            if trade.side == "BUY":
                bought_today[asset] = trade.shares
                opening_cash += cash_change
        return bought_today

    def _book_trade(self, trade: Trade, rules: Rules) -> Decimal:
        asset = trade.asset_id
        self.trades.append(trade)
        change = trade.shares if trade.side == "BUY" else -trade.shares
        cash_change = -rules.money(trade.price * change) - trade.fee
        self.margin.cash += cash_change
        shares = self.holdings.get(asset, 0) + change
        if shares:
            self.holdings[asset] = shares
        else:
            self.holdings.pop(asset, None)
        return cash_change

    def _settle_financing(self, current: date) -> None:
        margin = self.margin
        margin.phase = "CLOSE"
        margin.accrue(current, 1)
        if margin.risk_control_active():
            margin.repay(current, source="RISK_CONTROL")
        elif margin.mode == "auto":
            margin.repay(current, source="SYSTEM")
        margin.risk(current, self.marks)

    def close_session(
        self, day: MarketDay, market: dict[str, MarketRow], bought_today: dict[str, int], rules: Rules,
    ) -> tuple[Decimal, AccountDay]:
        for asset, row in market.items():
            if asset not in self.ledger.settled and row.close is not None and not row.suspended:
                self.marks[asset] = row.close
        for asset in self.holdings:
            row = market.get(asset)
            if asset not in self.marks or row is None or (not row.suspended and row.close is None):
                raise MarketDataError(f"{day.trading_date}: missing valuation price for {asset}")
        margin = self.margin
        if rules.financing_enabled:
            self._settle_financing(day.trading_date)
        receivables = sum((entry[1] for entry in self.ledger.receivables.values()), Decimal(0))
        raw_market_value = sum((self.marks[asset] * shares for asset, shares in self.holdings.items()), Decimal(0))
        assets = rules.money(self.margin.cash + raw_market_value + receivables)
        market_value = assets - self.margin.cash - receivables
        nav = assets - margin.loan_principal - margin.interest_due
        positions = tuple(
            ValuedPosition(
                asset_id=asset, shares=shares, mark=self.marks[asset], market_value=rules.money(self.marks[asset] * shares),
                sellable_shares=shares - bought_today.get(asset, 0) - self.ledger.locked_shares(asset),
            )
            for asset, shares in sorted(self.holdings.items())
        )
        return nav, AccountDay(
            trading_date=day.trading_date, cash=self.margin.cash, positions=positions,
            receivables=receivables, market_value=market_value,
            financing_enabled=rules.financing_enabled, total_assets=assets, equity=nav,
            loan_principal=margin.loan_principal, interest_due=margin.interest_due, total_interest=margin.total_interest,
            equity_ratio=nav / assets if assets > 0 else None, risk_status=margin.risk_status,
            financing_mode=margin.mode, available_credit=margin.credit(self.marks) if rules.financing_enabled else Decimal(0),
        )

    def snapshot(
        self, day: MarketDay, market: dict[str, MarketRow], dataset: Dataset, account: AccountDay,
    ) -> Snapshot:
        return Snapshot(
            trading_date=day.trading_date,
            decision_at=day.decision_at,
            factors=tuple(
                {
                    "asset_id": row.asset_id,
                    "values": {
                        column: value for column, value in row.values.items()
                        if dataset.factor_columns is None or column in dataset.factor_columns
                    },
                }
                for row in sorted(day.factors, key=lambda row: row.asset_id)
                if row.available_at <= day.decision_at
            ),
            eligible_assets=tuple(sorted(
                asset for asset, row in market.items()
                if row.in_universe and row.buyable and not row.suspended and asset in self.marks
            )),
            cash=account.cash, financing_enabled=account.financing_enabled,
            equity=account.equity, total_assets=account.total_assets,
            loan_principal=account.loan_principal, interest_due=account.interest_due,
            equity_ratio=account.equity_ratio, risk_status=account.risk_status,
            financing_mode=account.financing_mode, available_credit=account.available_credit,
            positions=tuple(
                Position(asset_id=item.asset_id, shares=item.shares, sellable_shares=item.sellable_shares)
                for item in account.positions
            ),
        )

    def plan_orders(self, raw_decision: Decision, market: dict[str, MarketRow], nav: Decimal) -> Decision:
        try:
            decision = decision_adapter.validate_python(raw_decision)
            if not self.rules.financing_enabled and (decision.financing is not None or decision.financing_mode is not None):
                raise ValueError("financing instructions require a financing account")
            amount = getattr(decision.financing, "amount", None)
            if amount is not None and amount != self.rules.money(amount):
                raise ValueError("financing amount exceeds configured precision")
            self.orders = target_orders(decision, self.holdings, market, self.marks, nav, self.rules)
        except ValueError as error:
            raise StrategyDecisionError(str(error)) from error
        self.pending = decision
        return decision

    def warmup_decision(
        self, strategy: Strategy, dataset: Dataset, index: int, market: dict[str, MarketRow],
        account: AccountDay, *, orders_enabled: bool,
    ) -> DecisionDay | None:
        day = dataset.days[index]
        snapshot = self.snapshot(day, market, dataset, account).model_copy(update={
            "phase": "warmup", "orders_enabled": orders_enabled,
        })
        decision = strategy.on_day(snapshot)
        if orders_enabled:
            planned = self.plan_orders(decision, market, account.equity)
            return DecisionDay(trading_date=day.trading_date, decision=planned)

        # Earlier warmup decisions must match the SDK schema but cannot place orders.
        try:
            decision_adapter.validate_python(decision)
        except ValueError as error:
            raise StrategyDecisionError(str(error)) from error
        return None

    def scoring_decision(
        self, strategy: Strategy, dataset: Dataset, index: int, market: dict[str, MarketRow],
        account: AccountDay, *, with_history: bool,
    ) -> DecisionDay | None:
        if self.rules.financing_enabled and self.margin.risk_control_active():
            self.orders = {}
            self.pending = None
            return None
        if index == len(dataset.days) - 1:
            return None

        day = dataset.days[index]
        snapshot = self.snapshot(day, market, dataset, account)
        if with_history:
            snapshot = snapshot.model_copy(update={"phase": "test", "orders_enabled": True})
        decision = self.plan_orders(strategy.on_day(snapshot), market, account.equity)
        return DecisionDay(trading_date=day.trading_date, decision=decision)


def _scoring_index(dates: tuple[date, ...], start: date | None) -> int:
    if start is None:
        return 0
    if start not in dates or start in (dates[0], dates[-1]):
        raise MarketDataError("official history requires a warmup and at least two scoring sessions")
    return dates.index(start)


def evaluate(
    dataset: Dataset, strategy: Strategy, rules: Rules, seed: int = 0,
    *, on_progress: Callable[[date], None] | None = None, scoring_start_date: date | None = None,
) -> EvaluationResult:
    dates = tuple(day.trading_date for day in dataset.days)
    scoring_index = _scoring_index(dates, scoring_start_date)
    portfolio = _Portfolio(rules)
    margin = portfolio.margin
    equity: list[EquityPoint] = []
    accounts: list[AccountDay] = []
    decisions: list[DecisionDay] = []
    opening_decision = None
    events_by_date: dict[date, list[CorporateAction]] = {}
    for event in dataset.corporate_actions:
        events_by_date.setdefault(event.effective_date, []).append(event)
    strategy.initialize(StrategyContext(seed=seed))

    previous = None
    for index, day in enumerate(dataset.days):
        market = {row.asset_id: row for row in day.market}
        portfolio.open_session(day, market, events_by_date.get(day.trading_date, []), previous)
        is_warmup = index < scoring_index
        bought_today = {} if is_warmup else portfolio.execute_orders(day, market, rules)
        nav, account = portfolio.close_session(day, market, bought_today, rules)
        if is_warmup:
            opening_decision = portfolio.warmup_decision(
                strategy, dataset, index, market, account, orders_enabled=index + 1 == scoring_index,
            )
        else:
            accounts.append(account)
            equity.append(EquityPoint(trading_date=day.trading_date, equity=nav))
            decision = portfolio.scoring_decision(
                strategy, dataset, index, market, account, with_history=scoring_start_date is not None,
            )
            if decision is not None:
                decisions.append(decision)
        previous = day.trading_date
        if on_progress is not None:
            on_progress(day.trading_date)

    high = rules.initial_cash
    drawdown = Decimal(0)
    for point in equity:
        high = max(high, point.equity)
        drawdown = max(drawdown, (high - point.equity) / high)
    return EvaluationResult(
        metrics=Metrics(
            initial_cash=rules.money(rules.initial_cash),
            final_equity=equity[-1].equity,
            net_return=equity[-1].equity / rules.initial_cash - 1,
            max_drawdown=drawdown,
            total_fees=rules.money(sum((trade.fee for trade in portfolio.trades), Decimal(0))),
            total_interest=margin.total_interest, final_debt=margin.loan_principal + margin.interest_due,
            bankrupt=margin.bankrupt,
        ),
        equity=tuple(equity),
        trades=tuple(portfolio.trades),
        order_shortfalls=tuple(portfolio.shortfalls),
        accounts=tuple(accounts),
        decisions=tuple(decisions),
        adjustments=tuple(portfolio.ledger.adjustments),
        financing=tuple(margin.events),
        input_window=EvaluationWindow(
            input_start_date=dates[0], scoring_start_date=scoring_start_date,
            end_date=dates[-1], warmup_days=scoring_index, opening_decision=opening_decision,
        ) if scoring_start_date is not None else None,
    )


def shortfall(day: MarketDay, asset: str, quantity: int, reason: ShortfallReason) -> OrderShortfall:
    return OrderShortfall(
        trading_date=day.trading_date, asset_id=asset, side="BUY" if quantity > 0 else "SELL",
        shares=abs(quantity), reason=reason,
    )


def _round_target(current: int, desired: Decimal, lot: int, allow_odd_lot_sale: bool) -> int:
    if desired >= current:
        return current + int((desired - current) // lot) * lot
    if allow_odd_lot_sale:
        return int(desired // lot) * lot
    return current - int((current - desired) // lot) * lot


def target_orders(
    decision: Decision, holdings: dict[str, int], market: dict[str, MarketRow],
    marks: dict[str, Decimal], nav: Decimal, rules: Rules,
) -> dict[str, int]:
    if not isinstance(decision, Target):
        return {}
    weights = {weight.asset_id: weight.weight_bps for weight in decision.weights}
    exposure_limit = rules.max_exposure_bps if rules.financing_enabled else BASIS_POINTS
    if len(weights) != len(decision.weights) or sum(weights.values()) > exposure_limit:
        raise ValueError("duplicate assets or total weight above configured exposure limit")
    orders = {asset: -shares for asset, shares in holdings.items()}
    for asset, weight in weights.items():
        row = market.get(asset)
        if row is None or asset not in marks or weight > rules.max_weight_bps:
            raise ValueError("target asset or weight is not allowed")
        current = holdings.get(asset, 0)
        desired = nav * weight / BASIS_POINTS / marks[asset]
        target = _round_target(current, desired, row.lot_size or rules.lot_size, rules.allow_odd_lot_sale)
        if (not row.in_universe or not row.buyable or row.suspended) and (not current or target > current):
            raise ValueError("target would open or increase a position in an ineligible asset")
        orders[asset] = target - current
    return {asset: quantity for asset, quantity in orders.items() if quantity}


def _opening_restriction(row: MarketRow, buy: bool) -> ShortfallReason | None:
    if row.suspended:
        return "SUSPENDED"
    if buy and not row.in_universe:
        return "OUTSIDE_UNIVERSE"
    if not (row.buyable if buy else row.sellable):
        return "DIRECTION_BLOCKED"
    if row.open is None:
        return "OPEN_UNAVAILABLE"
    limit = row.upper_limit if buy else row.lower_limit
    if limit is not None and (row.open >= limit if buy else row.open <= limit):
        return "PRICE_LIMIT"
    return None


def _opening_capacity(
    trading_date: date, row: MarketRow, requested: int, rules: Rules,
) -> tuple[int, ShortfallReason]:
    shares = min(requested, rules.max_order_shares or requested)
    reason: ShortfallReason = "ORDER_LIMIT"
    if rules.max_participation_bps is not None:
        if row.opening_volume is None:
            raise MarketDataError(f"{trading_date}: missing opening volume for {row.asset_id}")
        capacity = row.opening_volume * rules.max_participation_bps // BASIS_POINTS
        if capacity < shares:
            shares, reason = capacity, "VOLUME_LIMIT"
    return shares, reason


def _execution_price(row: MarketRow, direction: int, costs: TradingCosts, rules: Rules) -> Decimal | None:
    buy = direction > 0
    limit = row.upper_limit if buy else row.lower_limit
    price = row.open * (BASIS_POINTS + direction * costs.slippage_bps) / BASIS_POINTS
    if rules.execution_model in ("next_open_cash_reserved", "margin_next_open") and (
        (row.upper_limit is not None and price > row.upper_limit)
        or (row.lower_limit is not None and price < row.lower_limit)
    ):
        return None
    if limit is not None:
        price = min(price, limit) if buy else max(price, limit)
    return price


def _buy_capacity(
    shares: int, held: int, lot: int, price: Decimal, cash: Decimal, costs: TradingCosts, rules: Rules,
    reason: ShortfallReason,
) -> tuple[int, ShortfallReason]:
    if rules.max_position_shares is not None and held + shares > rules.max_position_shares:
        shares = max(0, rules.max_position_shares - held)
        reason = "POSITION_LIMIT"
    if shares % lot:
        shares = shares // lot * lot
        reason = "LOT_SIZE"
    affordable = affordable_shares(shares, price, cash, costs, lot, rules)
    if affordable < shares:
        shares = affordable
        reason = "INSUFFICIENT_CASH"
    return shares, reason


def _sell_capacity(
    shares: int, available: int, lot: int, rules: Rules, reason: ShortfallReason,
) -> tuple[int, ShortfallReason]:
    if shares > available:
        shares = available
        reason = "INSUFFICIENT_SHARES"
    if not rules.allow_odd_lot_sale and shares % lot:
        shares = shares // lot * lot
        reason = "LOT_SIZE"
    return shares, reason


def execute_order(
    trading_date: date, row: MarketRow, quantity: int, cash: Decimal, held: int, rules: Rules,
    *, sellable: int | None = None,
) -> tuple[Trade | None, int, ShortfallReason]:
    buy = quantity > 0
    requested = abs(quantity)
    blocked = _opening_restriction(row, buy)
    if blocked is not None:
        return None, quantity, blocked

    costs = rules.costs_on(trading_date)
    shares, reason = _opening_capacity(trading_date, row, requested, rules)
    direction = 1 if buy else -1
    price = _execution_price(row, direction, costs, rules)
    if price is None:
        return None, quantity, "SLIPPAGE_OUTSIDE_LIMIT"
    lot = row.lot_size or rules.lot_size

    if buy:
        shares, reason = _buy_capacity(shares, held, lot, price, cash, costs, rules, reason)
    else:
        available = held if sellable is None else sellable
        shares, reason = _sell_capacity(shares, available, lot, rules, reason)
    missed = (requested - shares) * direction
    if not shares:
        return None, missed, reason
    amount = rules.money(price * shares)
    commission, tax, transfer = transaction_costs(amount, buy, costs, rules)
    fee = commission + tax + transfer
    if not buy and cash + amount < fee:
        return None, quantity, "INSUFFICIENT_CASH"
    return Trade(
        trading_date=trading_date, asset_id=row.asset_id, side="BUY" if buy else "SELL",
        shares=shares, price=price, fee=fee, reference_price=row.open,
        commission=commission, tax=tax, transfer_fee=transfer,
    ), missed, reason


def transaction_costs(
    amount: Decimal, buy: bool, costs: TradingCosts, rules: Rules,
) -> tuple[Decimal, Decimal, Decimal]:
    rate = costs.fee_bps if buy or costs.sell_fee_bps is None else costs.sell_fee_bps
    commission = max(costs.min_commission, rules.money(amount * rate / BASIS_POINTS))
    tax = Decimal(0) if buy else rules.money(amount * costs.sell_tax_bps / BASIS_POINTS)
    transfer = rules.money(amount * costs.transfer_fee_bps / BASIS_POINTS)
    return commission, tax, transfer


def affordable_shares(
    quantity: int, price: Decimal, cash: Decimal, costs: TradingCosts, lot: int, rules: Rules,
) -> int:
    low, high = 0, quantity // lot
    while low < high:
        mid = (low + high + 1) // 2
        amount = rules.money(price * mid * lot)
        if amount + sum(transaction_costs(amount, True, costs, rules)) <= cash:
            low = mid
        else:
            high = mid - 1
    return low * lot
