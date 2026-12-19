"""Optional financing on top of the main evaluator's matching and corporate ledger."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_DOWN
from typing import Literal

from .contracts import FinancingEvent, OrderShortfall, Trade
from .evaluator import CorporateLedger, MarketDataError, MarketDay, MarketRow, execute_order, shortfall, transaction_costs
from .sdk import Borrow, FinancingInstruction, FinancingMode, Repay, RiskStatus
from .trading_rules import BASIS_POINTS, Rules


@dataclass
class MarginAccount:
    cash: Decimal
    holdings: dict[str, int]
    marks: dict[str, Decimal]
    ledger: CorporateLedger
    rules: Rules
    loan_principal: Decimal = Decimal(0)
    interest_due: Decimal = Decimal(0)
    total_interest: Decimal = Decimal(0)
    exact_interest: Decimal = Decimal(0)
    risk_status: RiskStatus = "NORMAL"
    bankrupt: bool = False
    events: list[FinancingEvent] = field(default_factory=list)
    phase: Literal["OPEN", "CLOSE"] = "OPEN"
    mode: FinancingMode = "auto"

    def risk_control_active(self) -> bool:
        return self.bankrupt or self.risk_status == "FORCED_LIQUIDATION"

    def credit(self, marks: dict[str, Decimal]) -> Decimal:
        if self.risk_control_active():
            return Decimal(0)
        _, _, equity = self.values(marks)
        room = equity * (Decimal(self.rules.max_exposure_bps) / BASIS_POINTS - 1) - self.loan_principal - self.interest_due
        return max(Decimal(0), room.quantize(Decimal(1).scaleb(-self.rules.money_decimals), rounding=ROUND_DOWN))

    def record(self, current: date, kind: str, **changes) -> None:
        self.events.append(FinancingEvent(
            trading_date=current, kind=kind, phase=self.phase, risk_status=self.risk_status, **changes,
        ))

    def values(self, marks: dict[str, Decimal]) -> tuple[Decimal, Decimal, Decimal]:
        stocks = self.rules.money(sum((marks[asset] * shares for asset, shares in self.holdings.items()), Decimal(0)))
        assets = self.cash + stocks + sum((item[1] for item in self.ledger.receivables.values()), Decimal(0))
        return stocks, assets, assets - self.loan_principal - self.interest_due

    def accrue(self, current: date, days: int) -> None:
        if days <= 0 or self.loan_principal <= 0:
            return
        self.exact_interest += self.loan_principal * self.rules.annual_interest_rate * days / 365
        charge = self.rules.money(self.exact_interest) - self.total_interest
        self.total_interest += charge
        self.interest_due += charge
        if charge:
            self.record(current, "INTEREST", interest_delta=charge, note=f"自然日 {days} 天，Actual/365 单利")

    def repay(self, current: date, amount: Decimal | None = None, *, source: str = "SYSTEM") -> None:
        budget = self.cash if amount is None else min(self.cash, amount)
        interest = min(budget, self.interest_due)
        principal = min(budget - interest, self.loan_principal)
        executed = interest + principal
        if executed <= 0:
            if amount is not None:
                self.record(current, "REPAY", source=source, requested_amount=amount, status="REJECTED",
                            reason="NO_DEBT" if self.loan_principal + self.interest_due <= 0 else "INSUFFICIENT_CASH")
            return
        self.cash -= executed
        self.interest_due -= interest
        self.loan_principal -= principal
        partial = amount is not None and executed < amount
        reason = None
        if partial:
            reason = "NO_DEBT" if self.loan_principal + self.interest_due == 0 else "INSUFFICIENT_CASH"
        self.record(current, "REPAY", cash_delta=-interest-principal,
                    principal_delta=-principal, interest_delta=-interest, note="优先还息，再还本金",
                    source=source, requested_amount=amount, executed_amount=executed,
                    status="PARTIAL" if partial else "FILLED", reason=reason)

    def instruction(self, current: date, request: FinancingInstruction | None, marks: dict[str, Decimal], *, forced: bool = False) -> None:
        if request is None:
            return
        if not isinstance(request, Borrow):
            amount = request.amount if isinstance(request, Repay) else self.loan_principal + self.interest_due
            self.repay(current, amount, source="STRATEGY")
            return

        amount = Decimal(0) if forced else min(request.amount, self.credit(marks))
        self.cash += amount
        self.loan_principal += amount
        status, reason = "FILLED", None
        if amount != request.amount:
            status = "PARTIAL" if amount else "REJECTED"
            reason = "RISK_CONTROL" if forced else "CREDIT_LIMIT"
        self.record(current, "BORROW", source="STRATEGY", requested_amount=request.amount,
                    executed_amount=amount, cash_delta=amount, principal_delta=amount,
                    status=status, reason=reason)

    def risk(self, current: date, marks: dict[str, Decimal]) -> None:
        stocks, assets, equity = self.values(marks)
        debt = self.loan_principal + self.interest_due
        previous = self.risk_status
        if equity <= 0:
            self.bankrupt = True
        if self.bankrupt:
            status = "DEFAULTED" if not self.holdings and not self.ledger.receivables and debt > 0 else "BANKRUPT"
        elif debt > 0 and (equity < assets * self.rules.liquidation_equity_ratio
                          or previous == "FORCED_LIQUIDATION" and stocks > equity * self.rules.max_exposure_bps / BASIS_POINTS):
            status = "FORCED_LIQUIDATION"
        elif debt > 0 and equity < assets * self.rules.warning_equity_ratio:
            status = "WARNING"
        else:
            status = "NORMAL"
        self.risk_status = status
        if status != previous:
            self.record(current, "RISK_STATUS", note=f"{previous} → {status}；净资产 {equity}，总资产 {assets}")

    def quantity(self, day: MarketDay, asset: str, requested: int, marks: dict[str, Decimal], *, sell: bool = False) -> int:
        row = next(row for row in day.market if row.asset_id == asset)
        held = self.holdings.get(asset, 0)
        if sell and self.bankrupt:
            return held
        stocks, _, equity = self.values(marks)
        if sell and stocks <= equity * self.rules.max_exposure_bps / BASIS_POINTS:
            return 0
        costs = self.rules.costs_on(day.trading_date)
        price = marks[asset] * (BASIS_POINTS + (-1 if sell else 1) * costs.slippage_bps) / BASIS_POINTS
        # execute_order rejects prices outside either limit in this versioned model.
        lot = row.lot_size or self.rules.lot_size

        def allowed(shares: int) -> bool:
            amount = self.rules.money(price * shares)
            removed = self.rules.money(marks[asset] * shares)
            fee = sum(transaction_costs(amount, not sell, costs, self.rules))
            after_equity = equity + (amount - removed if sell else removed - amount) - fee
            after_stocks = stocks + (-removed if sell else removed)
            return after_equity > 0 and after_stocks <= after_equity * self.rules.max_exposure_bps / BASIS_POINTS

        if sell:
            return _minimum_sale(held, lot, allowed)
        return _maximum_purchase(requested, lot, allowed)

    def _opening_marks(self, day: MarketDay, market: dict[str, MarketRow]) -> dict[str, Decimal]:
        marks = dict(self.marks)
        for asset, row in market.items():
            if row.open is not None and not row.suspended and asset not in self.ledger.settled:
                marks[asset] = row.open
        for asset in self.holdings:
            if asset not in marks or asset not in market:
                raise MarketDataError(f"{day.trading_date}: missing opening valuation for {asset}")
        return marks

    def _set_mode(self, current: date, mode: FinancingMode | None, request: FinancingInstruction | None) -> None:
        if mode is None and request is None:
            return
        next_mode = mode or "manual"
        if next_mode != self.mode:
            self.mode = next_mode
            self.record(current, "MODE_CHANGE", source="STRATEGY", note=f"融资模式 → {self.mode}")

    def _opening_risk(self, current: date, marks: dict[str, Decimal]) -> bool:
        if self.mode == "auto":
            self.repay(current)
        self.risk(current, marks)
        return self.risk_control_active()

    def _liquidation_orders(
        self, day: MarketDay, orders: dict[str, int], shortfalls: list[OrderShortfall],
        marks: dict[str, Decimal], request: FinancingInstruction | None,
    ) -> list[tuple[str, int]]:
        self.instruction(day.trading_date, request, marks, forced=True)
        self.repay(day.trading_date, source="RISK_CONTROL")
        self.risk(day.trading_date, marks)
        for asset, quantity in sorted(orders.items()):
            shortfalls.append(shortfall(day, asset, quantity, "RISK_CONTROL_CANCELLED"))
        return [(asset, -shares) for asset, shares in sorted(self.holdings.items())]

    def _order_budget(
        self, day: MarketDay, row: MarketRow, quantity: int, marks: dict[str, Decimal],
    ) -> tuple[Decimal, bool]:
        """Return the cash budget and whether leverage is the binding constraint."""
        if quantity <= 0 or row.open is None or row.suspended:
            return self.cash, False
        cap = self.quantity(day, row.asset_id, quantity, marks)
        costs = self.rules.costs_on(day.trading_date)
        amount = self.rules.money(row.open * (1 + costs.slippage_bps / BASIS_POINTS) * cap)
        cap_budget = amount + sum(transaction_costs(amount, True, costs, self.rules)) if cap else Decimal(0)
        budget = cap_budget if self.mode == "auto" else min(self.cash, cap_budget)
        return budget, cap < quantity and budget >= cap_budget

    def _match_order(
        self, day: MarketDay, row: MarketRow, quantity: int, marks: dict[str, Decimal],
        bought: dict[str, int], shortfalls: list[OrderShortfall], forced: bool,
    ) -> Trade | None:
        asset = row.asset_id
        if forced:
            quantity = -self.quantity(day, asset, -quantity, marks, sell=True)
        if not quantity:
            return None
        budget, leverage_limited = self._order_budget(day, row, quantity, marks)
        held = self.holdings.get(asset, 0)
        trade, missed, reason = execute_order(
            day.trading_date, row, quantity, budget, held, self.rules,
            sellable=held - self.ledger.locked_shares(asset) - bought.get(asset, 0),
        )
        if missed:
            if leverage_limited and reason == "INSUFFICIENT_CASH":
                reason = "LEVERAGE_LIMIT"
            shortfalls.append(OrderShortfall(
                trading_date=day.trading_date, asset_id=asset, side="BUY" if missed > 0 else "SELL",
                shares=abs(missed), reason=reason, source="RISK_CONTROL" if forced else "STRATEGY",
            ))
        if forced and trade is not None:
            return trade.model_copy(update={"source": "RISK_CONTROL"})
        return trade

    def _book_trade(self, trade: Trade, bought: dict[str, int]) -> None:
        asset = trade.asset_id
        amount = self.rules.money(trade.price * trade.shares)
        if trade.side == "BUY":
            loan = max(Decimal(0), amount + trade.fee - self.cash)
            if loan:
                self.cash += loan
                self.loan_principal += loan
                self.record(trade.trading_date, "BORROW", cash_delta=loan, principal_delta=loan, executed_amount=loan)
            self.cash -= amount + trade.fee
            self.holdings[asset] = self.holdings.get(asset, 0) + trade.shares
            bought[asset] = bought.get(asset, 0) + trade.shares
            return
        self.cash += amount - trade.fee
        self.holdings[asset] -= trade.shares
        if not self.holdings[asset]:
            self.holdings.pop(asset)
        if trade.source == "RISK_CONTROL":
            self.repay(trade.trading_date, source="RISK_CONTROL")
        elif self.mode == "auto":
            self.repay(trade.trading_date)

    def session(
        self, day: MarketDay, orders: dict[str, int], trades: list[Trade], shortfalls: list[OrderShortfall],
        request: FinancingInstruction | None = None, mode: FinancingMode | None = None,
    ) -> dict[str, int]:
        market = {row.asset_id: row for row in day.market}
        marks = self._opening_marks(day, market)
        self._set_mode(day.trading_date, mode, request)
        forced = self._opening_risk(day.trading_date, marks)
        if forced:
            pending = self._liquidation_orders(day, orders, shortfalls, marks, request)
        else:
            pending = sorted(orders.items(), key=lambda item: (item[1] > 0, item[0]))

        # Apply voluntary financing exactly once, after sells and before the first buy.
        bought: dict[str, int] = {}
        funded = forced
        for asset, requested in pending:
            if requested > 0 and not funded:
                self.instruction(day.trading_date, request, marks)
                funded = True
            row = market.get(asset)
            if row is None:
                shortfalls.append(shortfall(day, asset, requested, "OPEN_UNAVAILABLE"))
                continue
            trade = self._match_order(day, row, requested, marks, bought, shortfalls, forced)
            if trade is not None:
                self._book_trade(trade, bought)
                trades.append(trade)
        if not funded:
            self.instruction(day.trading_date, request, marks)
        if forced:
            self.risk(day.trading_date, marks)
        return bought


def _minimum_sale(held: int, lot: int, allowed: Callable[[int], bool]) -> int:
    if not allowed(held):
        return held
    low, high = 1, (held + lot - 1) // lot
    while low < high:
        mid = (low + high) // 2
        if allowed(min(held, mid * lot)):
            high = mid
        else:
            low = mid + 1
    return min(held, low * lot)


def _maximum_purchase(requested: int, lot: int, allowed: Callable[[int], bool]) -> int:
    low, high = 0, requested // lot
    while low < high:
        mid = (low + high + 1) // 2
        if allowed(mid * lot):
            low = mid
        else:
            high = mid - 1
    return low * lot
