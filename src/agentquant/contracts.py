"""Versioned messages shared across API, evaluator, and worker."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from .sdk import Contract, Decision, FinancingMode, Position, RiskStatus
from .strategy_package import ArchiveRuntime
from .trading_rules import Rules

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
RunStatus = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]
RunKind = Literal["validation", "official", "smoke"]


class BaselineSource(Contract):
    kind: Literal["baseline"]
    baseline_id: Identifier


class ArchiveSource(Contract):
    kind: Literal["archive"]
    upload_id: UUID


class CreateSubmission(Contract):
    name: Title
    source: Annotated[BaselineSource | ArchiveSource, Field(discriminator="kind")]


class Submission(CreateSubmission):
    id: UUID
    created_at: datetime
    version: int | None = None
    artifact_sha256: str | None = None


class CreateRun(Contract):
    submission_id: UUID
    dataset_id: Identifier
    test_window: Literal["quick", "full"] = "full"


class RunSpec(Contract):
    run_id: UUID
    submission_id: UUID
    baseline_id: Identifier | None = None
    dataset_id: Identifier
    rules_version: Identifier
    seed: int = 0
    kind: RunKind = "validation"
    test_window: Literal["quick", "full"] | None = None
    dataset_sha256: str | None = None
    archive: ArchiveRuntime | None = None
    trading_rules: Rules | None = None
    max_attempts: Annotated[int, Field(ge=1, le=10)] = 2
    scoring_start_date: date | None = None

    @model_validator(mode="after")
    def check_source(self) -> "RunSpec":
        if (self.baseline_id is None) == (self.archive is None):
            raise ValueError("exactly one strategy source is required")
        if self.trading_rules is not None and self.trading_rules.version != self.rules_version:
            raise ValueError("rules snapshot does not match its version")
        if self.kind == "smoke" and self.archive is None:
            raise ValueError("smoke tests require an archive")
        if self.scoring_start_date is not None and self.kind != "official":
            raise ValueError("history window is only available for official tasks")
        return self


class Metrics(Contract):
    initial_cash: Decimal
    final_equity: Decimal
    net_return: Decimal
    max_drawdown: Decimal
    total_fees: Decimal
    total_interest: Decimal = Decimal(0)
    final_debt: Decimal = Decimal(0)
    bankrupt: bool = False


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
    source: Literal["STRATEGY", "RISK_CONTROL"] = "STRATEGY"


class TradePage(Contract):
    offset: int
    limit: int
    total: int
    items: tuple[Trade, ...]


ShortfallReason = Literal[
    "CORPORATE_ACTION", "SUSPENDED", "OUTSIDE_UNIVERSE", "DIRECTION_BLOCKED", "PRICE_LIMIT",
    "OPEN_UNAVAILABLE", "ORDER_LIMIT", "POSITION_LIMIT", "LOT_SIZE", "INSUFFICIENT_CASH",
    "INSUFFICIENT_SHARES", "VOLUME_LIMIT", "SLIPPAGE_OUTSIDE_LIMIT",
    "LEVERAGE_LIMIT", "RISK_CONTROL_CANCELLED",
]


class OrderShortfall(Contract):
    trading_date: date
    asset_id: str
    side: Literal["BUY", "SELL"]
    shares: int
    reason: ShortfallReason
    source: Literal["STRATEGY", "RISK_CONTROL"] = "STRATEGY"


class AccountDay(Contract):
    trading_date: date
    cash: Decimal
    positions: tuple["ValuedPosition", ...]
    receivables: Decimal = Decimal(0)
    market_value: Decimal | None = None
    financing_enabled: bool = False
    total_assets: Decimal = Decimal(0)
    equity: Decimal = Decimal(0)
    loan_principal: Decimal = Decimal(0)
    interest_due: Decimal = Decimal(0)
    total_interest: Decimal = Decimal(0)
    equity_ratio: Decimal | None = None
    risk_status: RiskStatus = "NORMAL"
    financing_mode: FinancingMode = "auto"
    available_credit: Decimal = Decimal(0)


class FinancingEvent(Contract):
    trading_date: date
    phase: Literal["OPEN", "CLOSE"] = "OPEN"
    kind: Literal["BORROW", "REPAY", "INTEREST", "RISK_STATUS", "MODE_CHANGE"]
    cash_delta: Decimal = Decimal(0)
    principal_delta: Decimal = Decimal(0)
    interest_delta: Decimal = Decimal(0)
    risk_status: RiskStatus = "NORMAL"
    note: str = ""
    source: Literal["SYSTEM", "STRATEGY", "RISK_CONTROL"] = "SYSTEM"
    requested_amount: Decimal | None = None
    executed_amount: Decimal = Decimal(0)
    status: Literal["FILLED", "PARTIAL", "REJECTED"] = "FILLED"
    reason: str | None = None


class ValuedPosition(Position):
    mark: Decimal | None = None
    market_value: Decimal | None = None


class AccountAdjustment(Contract):
    trading_date: date
    action_id: str
    asset_id: str
    kind: Literal["DIVIDEND", "SHARE_CHANGE", "CASH_SETTLEMENT", "PAYMENT", "LEGACY_ACTION"]
    cash_delta: Decimal = Decimal(0)
    receivable_delta: Decimal = Decimal(0)
    shares_delta: int = 0
    tax: Decimal = Decimal(0)


class DecisionDay(Contract):
    trading_date: date
    decision: Decision


class EvaluationWindow(Contract):
    input_start_date: date
    scoring_start_date: date
    end_date: date
    warmup_days: int
    opening_decision: DecisionDay | None = None


class EvaluationResult(Contract):
    metrics: Metrics
    equity: tuple[EquityPoint, ...]
    trades: tuple[Trade, ...]
    order_shortfalls: tuple[OrderShortfall, ...] = ()
    accounts: tuple[AccountDay, ...] = ()
    decisions: tuple[DecisionDay, ...] = ()
    adjustments: tuple[AccountAdjustment, ...] = ()
    financing: tuple[FinancingEvent, ...] = ()
    input_window: EvaluationWindow | None = None


class ReplayQuote(Contract):
    asset_id: str
    open: Decimal | None
    close: Decimal | None
    suspended: bool = False


class ReplayDay(Contract):
    trading_date: date
    quotes: tuple[ReplayQuote, ...]


class ReplayMarket(Contract):
    full_quotes: bool
    days: tuple[ReplayDay, ...]


class SmokeStatus(Contract):
    configured: bool
    passed: bool
    latest: "Run | None"


class RunError(Contract):
    code: str
    message: str


class RunAttempt(Contract):
    number: int
    status: Literal["RUNNING", "EXPIRED", "SUCCEEDED", "FAILED"]
    started_at: datetime
    heartbeat_at: datetime
    finished_at: datetime | None
    completed_through: date | None
    error: RunError | None


class ErrorResponse(RunError):
    request_id: UUID


class Run(Contract):
    id: UUID
    submission_id: UUID
    dataset_id: Identifier
    rules_version: Identifier
    status: RunStatus
    created_at: datetime
    error: RunError | None = None
    kind: RunKind = "validation"
    test_window: Literal["quick", "full"] = "full"
    scoring_start_date: date | None = None


class CatalogEntry(Contract):
    id: Identifier
    name: str


class Catalog(Contract):
    mode: Literal["demo"] = "demo"
    datasets: tuple[CatalogEntry, ...]
    baselines: tuple[CatalogEntry, ...]
