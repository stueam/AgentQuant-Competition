"""Versioned messages shared across API, evaluator, and worker."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from .sdk import Contract, Decision, Snapshot

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
RunStatus = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]


class StrategyParameters(Contract):
    factor: Literal["f001", "f002", "f003"] = "f001"
    top_k: Annotated[int, Field(strict=True, ge=1, le=8)] = 1
    exposure_bps: Annotated[int, Field(strict=True, ge=100, le=10_000)] = 5000
    rebalance_days: Annotated[int, Field(strict=True, ge=1, le=20)] = 1
    ascending: bool = False


class BaselineSource(Contract):
    kind: Literal["baseline"]
    baseline_id: Identifier
    parameters: StrategyParameters = Field(default_factory=StrategyParameters)


class CreateSubmission(Contract):
    name: Title
    source: BaselineSource
    team_id: UUID | None = None


class Submission(CreateSubmission):
    id: UUID
    created_at: datetime


class CreateRun(Contract):
    submission_id: UUID
    dataset_id: Identifier


class RunSpec(Contract):
    run_id: UUID
    submission_id: UUID
    baseline_id: Identifier
    dataset_id: Identifier
    rules_version: Identifier
    seed: int = 0
    parameters: StrategyParameters = Field(default_factory=StrategyParameters)
    kind: Literal["validation", "test"] = "validation"
    batch_id: UUID | None = None


class Metrics(Contract):
    initial_cash: Decimal
    final_equity: Decimal
    net_return: Decimal
    max_drawdown: Decimal
    total_fees: Decimal


class EquityPoint(Contract):
    trading_date: date
    equity: Decimal


class Trade(Contract):
    trading_date: date
    asset_id: str
    side: Literal["BUY", "SELL"]
    shares: int
    price: Decimal
    fee: Decimal
    reference_price: Decimal | None = None
    commission: Decimal | None = None
    tax: Decimal | None = None
    transfer_fee: Decimal | None = None


class Rejection(Contract):
    trading_date: date
    asset_id: str
    side: Literal["BUY", "SELL"]
    requested_shares: int
    filled_shares: int
    reason: str


class ValuedPosition(Contract):
    asset_id: str
    shares: int
    sellable_shares: int
    mark: Decimal
    market_value: Decimal


class AccountPoint(Contract):
    trading_date: date
    cash: Decimal
    market_value: Decimal
    equity: Decimal
    positions: tuple[ValuedPosition, ...]


class PlannedOrder(Contract):
    asset_id: str
    side: Literal["BUY", "SELL"]
    shares: int


class DecisionRecord(Contract):
    trading_date: date
    decision: Decision
    orders: tuple[PlannedOrder, ...]
    snapshot: Snapshot | None = None


class EvaluationMetadata(Contract):
    engine_version: Literal["daily-v1"] = "daily-v1"
    dataset_id: str
    dataset_sha256: str
    rules_version: str
    rules_sha256: str
    seed: int
    execution_model: str
    parameters: dict[str, str | int | None]
    assumptions: tuple[str, ...]


class EvaluationResult(Contract):
    metrics: Metrics
    equity: tuple[EquityPoint, ...]
    trades: tuple[Trade, ...]
    rejections: tuple[Rejection, ...] = ()
    accounts: tuple[AccountPoint, ...] = ()
    decisions: tuple[DecisionRecord, ...] = ()
    metadata: EvaluationMetadata | None = None


class ReplayQuote(Contract):
    asset_id: str
    open: Decimal | None
    close: Decimal | None
    suspended: bool


class ReplayDay(Contract):
    trading_date: date
    quotes: tuple[ReplayQuote, ...]


class ReplayMarket(Contract):
    dataset_id: str
    price_mode: Literal["open-close"] = "open-close"
    days: tuple[ReplayDay, ...]


class RunError(Contract):
    code: str
    message: str


class Run(Contract):
    id: UUID
    submission_id: UUID
    dataset_id: Identifier
    rules_version: Identifier
    status: RunStatus
    created_at: datetime
    error: RunError | None = None
    kind: Literal["validation", "test"] = "validation"
    batch_id: UUID | None = None


class CatalogEntry(Contract):
    id: Identifier
    name: str


class Catalog(Contract):
    mode: Literal["demo"] = "demo"
    datasets: tuple[CatalogEntry, ...]
    baselines: tuple[CatalogEntry, ...]
