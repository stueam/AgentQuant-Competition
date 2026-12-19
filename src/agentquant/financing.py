"""Optional financing on top of the main evaluator's matching and corporate ledger."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_DOWN
from typing import Literal

from .contracts import FinancingEvent, OrderShortfall, Trade
from .evaluator import CorporateLedger, MarketDataError, MarketDay, execute_order, transaction_costs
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

    def credit(self, marks: dict[str, Decimal]) -> Decimal:
        if self.bankrupt or self.risk_status == "FORCED_LIQUIDATION":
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
        if interest + principal <= 0:
            if amount is not None:
                self.record(current, "REPAY", source=source, requested_amount=amount, status="REJECTED",
                            reason="NO_DEBT" if self.loan_principal + self.interest_due <= 0 else "INSUFFICIENT_CASH")
            return
        self.cash -= interest + principal
        self.interest_due -= interest
        self.loan_principal -= principal
        self.record(current, "REPAY", cash_delta=-interest-principal,
                    principal_delta=-principal, interest_delta=-interest, note="优先还息，再还本金",
                    source=source, requested_amount=amount, executed_amount=interest+principal,
                    status="PARTIAL" if amount is not None and interest+principal < amount else "FILLED",
                    reason=("NO_DEBT" if self.loan_principal+self.interest_due == 0 else "INSUFFICIENT_CASH")
                    if amount is not None and interest+principal < amount else None)

    def instruction(self, current: date, request: FinancingInstruction | None, marks: dict[str, Decimal], *, forced: bool = False) -> None:
        if request is None:
            return
        if isinstance(request, Borrow):
            amount = min(request.amount, self.credit(marks)) if not forced else Decimal(0)
            self.cash += amount
            self.loan_principal += amount
            self.record(current, "BORROW", source="STRATEGY", requested_amount=request.amount,
                executed_amount=amount, cash_delta=amount, principal_delta=amount,
                status="FILLED" if amount == request.amount else "PARTIAL" if amount else "REJECTED",
                reason=None if amount == request.amount else "RISK_CONTROL" if forced else "CREDIT_LIMIT")
        else:
            amount = request.amount if isinstance(request, Repay) else self.loan_principal+self.interest_due
            self.repay(current, amount, source="STRATEGY")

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
        low, high = 0, requested // lot
        while low < high:
            mid = (low + high + 1) // 2
            if allowed(mid * lot):
                low = mid
            else:
                high = mid - 1
        return low * lot

    def session(self, day: MarketDay, orders: dict[str, int], trades: list[Trade], shortfalls: list[OrderShortfall],
                request: FinancingInstruction | None = None, mode: FinancingMode | None = None) -> dict[str, int]:
        market = {row.asset_id: row for row in day.market}
        marks = dict(self.marks)
        for asset, row in market.items():
            if row.open is not None and not row.suspended and asset not in self.ledger.settled:
                marks[asset] = row.open
        for asset in self.holdings:
            if asset not in marks or asset not in market:
                raise MarketDataError(f"{day.trading_date}: missing opening valuation for {asset}")
        if mode is not None or request is not None:
            next_mode = mode or "manual"
            if next_mode != self.mode:
                self.mode = next_mode
                self.record(day.trading_date, "MODE_CHANGE", source="STRATEGY", note=f"融资模式 → {self.mode}")
        if self.mode == "auto":
            self.repay(day.trading_date)
        self.risk(day.trading_date, marks)
        forced = self.bankrupt or self.risk_status == "FORCED_LIQUIDATION"
        if forced:
            self.instruction(day.trading_date, request, marks, forced=True)
            self.repay(day.trading_date, source="RISK_CONTROL")
            self.risk(day.trading_date, marks)
            for asset, quantity in sorted(orders.items()):
                shortfalls.append(OrderShortfall(trading_date=day.trading_date, asset_id=asset,
                    side="BUY" if quantity > 0 else "SELL", shares=abs(quantity), reason="RISK_CONTROL_CANCELLED"))
            pending = [(asset, -shares) for asset, shares in sorted(self.holdings.items())]
        else:
            pending = sorted(orders.items(), key=lambda item: (item[1] > 0, item[0]))
        bought = {}
        funded = forced
        for asset, requested in pending:
            if requested > 0 and not funded:
                self.instruction(day.trading_date, request, marks)
                funded = True
            row = market.get(asset)
            if row is None:
                shortfalls.append(OrderShortfall(trading_date=day.trading_date, asset_id=asset,
                    side="BUY" if requested > 0 else "SELL", shares=abs(requested), reason="OPEN_UNAVAILABLE"))
                continue
            quantity = -self.quantity(day, asset, -requested, marks, sell=True) if forced else requested
            if not quantity:
                continue
            budget = self.cash
            limited = False
            if quantity > 0 and row.open is not None and not row.suspended:
                cap = self.quantity(day, asset, quantity, marks)
                limited = cap < quantity
                costs = self.rules.costs_on(day.trading_date)
                amount = self.rules.money(row.open * (1 + costs.slippage_bps / BASIS_POINTS) * cap)
                cap_budget = amount + sum(transaction_costs(amount, True, costs, self.rules)) if cap else Decimal(0)
                budget = cap_budget if self.mode == "auto" else min(self.cash, cap_budget)
            held = self.holdings.get(asset, 0)
            trade, missed, reason = execute_order(day.trading_date, row, quantity, budget, held, self.rules,
                sellable=held - self.ledger.locked_shares(asset) - bought.get(asset, 0))
            if missed:
                if limited and reason == "INSUFFICIENT_CASH" and (self.mode == "auto" or budget >= cap_budget):
                    reason = "LEVERAGE_LIMIT"
                shortfalls.append(OrderShortfall(trading_date=day.trading_date, asset_id=asset,
                    side="BUY" if missed > 0 else "SELL", shares=abs(missed), reason=reason,
                    source="RISK_CONTROL" if forced else "STRATEGY"))
            if trade is None:
                continue
            if forced:
                trade = trade.model_copy(update={"source": "RISK_CONTROL"})
            amount = self.rules.money(trade.price * trade.shares)
            if trade.side == "BUY":
                loan = max(Decimal(0), amount + trade.fee - self.cash)
                if loan:
                    self.cash += loan
                    self.loan_principal += loan
                    self.record(day.trading_date, "BORROW", cash_delta=loan, principal_delta=loan, executed_amount=loan)
                self.cash -= amount + trade.fee
                self.holdings[asset] = held + trade.shares
                bought[asset] = bought.get(asset, 0) + trade.shares
            else:
                self.cash += amount - trade.fee
                if held == trade.shares:
                    self.holdings.pop(asset)
                else:
                    self.holdings[asset] -= trade.shares
                if forced or self.mode == "auto":
                    self.repay(day.trading_date, source="RISK_CONTROL" if forced else "SYSTEM")
            trades.append(trade)
        if not funded:
            self.instruction(day.trading_date, request, marks)
        if forced:
            self.risk(day.trading_date, marks)
        return bought
