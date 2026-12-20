"""Entrant-facing daily protocol. This module does not load market data."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

FactorValue = Annotated[float, Field(allow_inf_nan=False)] | None
RiskStatus = Literal["NORMAL", "WARNING", "FORCED_LIQUIDATION", "BANKRUPT", "DEFAULTED"]
FinancingMode = Literal["auto", "manual"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FactorRow(Contract):
    asset_id: str
    values: dict[str, FactorValue]


class Position(Contract):
    asset_id: str
    shares: int
    sellable_shares: int


class Snapshot(Contract):
    schema_version: Literal["1"] = "1"
    trading_date: date
    decision_at: datetime
    factors: tuple[FactorRow, ...]
    eligible_assets: tuple[str, ...]
    cash: Decimal
    positions: tuple[Position, ...]
    financing_enabled: bool = False
    equity: Decimal = Decimal(0)
    total_assets: Decimal = Decimal(0)
    loan_principal: Decimal = Decimal(0)
    interest_due: Decimal = Decimal(0)
    equity_ratio: Decimal | None = None
    risk_status: RiskStatus = "NORMAL"
    financing_mode: FinancingMode = "auto"
    available_credit: Decimal = Decimal(0)
    phase: Literal["warmup", "test"] = "test"
    orders_enabled: bool = True


class StrategyContext(Contract):
    schema_version: Literal["1"] = "1"
    seed: int


class Borrow(Contract):
    action: Literal["BORROW"] = "BORROW"
    amount: Annotated[Decimal, Field(gt=0, le=1_000_000_000_000, decimal_places=2, allow_inf_nan=False)]


class Repay(Contract):
    action: Literal["REPAY"] = "REPAY"
    amount: Annotated[Decimal, Field(gt=0, le=1_000_000_000_000, decimal_places=2, allow_inf_nan=False)]


class RepayAll(Contract):
    action: Literal["REPAY_ALL"] = "REPAY_ALL"


FinancingInstruction = Annotated[Borrow | Repay | RepayAll, Field(discriminator="action")]


class FinancingDecision(Contract):
    financing: FinancingInstruction | None = None
    financing_mode: FinancingMode | None = None


class Keep(FinancingDecision):
    action: Literal["KEEP"] = "KEEP"


class Weight(Contract):
    asset_id: str
    weight_bps: Annotated[int, Field(strict=True, ge=1, le=15_000)]


class Target(FinancingDecision):
    action: Literal["TARGET"] = "TARGET"
    weights: tuple[Weight, ...]


Decision = Annotated[Keep | Target, Field(discriminator="action")]


class Strategy(Protocol):
    def initialize(self, context: StrategyContext) -> None: ...

    def on_day(self, snapshot: Snapshot) -> Decision: ...
