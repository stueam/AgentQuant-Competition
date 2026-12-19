"""Immutable rule parameters used by the daily evaluator."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .sdk import Contract

BASIS_POINTS = 10_000
FeeBps = Annotated[Decimal, Field(ge=0, lt=BASIS_POINTS, allow_inf_nan=False)]


class TradingCosts(Contract):
    fee_bps: FeeBps
    sell_fee_bps: FeeBps | None = None
    slippage_bps: FeeBps = Decimal(0)
    min_commission: Annotated[Decimal, Field(ge=0, allow_inf_nan=False)] = Decimal(0)
    sell_tax_bps: FeeBps = Decimal(0)
    transfer_fee_bps: FeeBps = Decimal(0)


class EffectiveCosts(TradingCosts):
    effective_date: date


class Rules(TradingCosts):
    version: str
    initial_cash: Annotated[Decimal, Field(gt=0)]
    lot_size: Annotated[int, Field(gt=0)]
    max_weight_bps: Annotated[int, Field(gt=0, le=15_000)] = BASIS_POINTS
    max_order_shares: Annotated[int, Field(gt=0)] | None = None
    max_position_shares: Annotated[int, Field(gt=0)] | None = None
    allow_odd_lot_sale: bool = True
    money_decimals: Annotated[int, Field(ge=0, le=6)] = 2
    rounding: Literal["ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_DOWN"] = "ROUND_HALF_UP"
    cost_schedule: tuple[EffectiveCosts, ...] = ()
    max_participation_bps: Annotated[int, Field(ge=1, le=BASIS_POINTS)] | None = None
    execution_model: Literal["next_open_sequential", "next_open_cash_reserved", "margin_next_open"] = "next_open_sequential"
    financing_enabled: bool = False
    max_exposure_bps: Annotated[int, Field(strict=True, ge=10_000, le=15_000)] = 15_000
    annual_interest_rate: Annotated[Decimal, Field(ge=0, le=1, allow_inf_nan=False)] = Decimal("0.08")
    warning_equity_ratio: Annotated[Decimal, Field(gt=0, lt=1, allow_inf_nan=False)] = Decimal("0.60")
    liquidation_equity_ratio: Annotated[Decimal, Field(gt=0, lt=1, allow_inf_nan=False)] = Decimal("0.55")

    @model_validator(mode="after")
    def validate_cost_schedule(self) -> "Rules":
        if self.financing_enabled != (self.execution_model == "margin_next_open"):
            raise ValueError("financing requires margin_next_open execution")
        if not self.financing_enabled and self.max_weight_bps > BASIS_POINTS:
            raise ValueError("cash accounts cannot exceed 100% per security")
        if self.liquidation_equity_ratio >= self.warning_equity_ratio:
            raise ValueError("liquidation ratio must be below warning ratio")
        dates = [entry.effective_date for entry in self.cost_schedule]
        if dates != sorted(set(dates)):
            raise ValueError("cost schedule dates must be unique and in order")
        if self.initial_cash != self.money(self.initial_cash):
            raise ValueError("initial cash exceeds the configured precision")
        if any(costs.min_commission != self.money(costs.min_commission) for costs in (self, *self.cost_schedule)):
            raise ValueError("minimum commission exceeds the configured precision")
        return self

    def costs_on(self, trading_date: date) -> TradingCosts:
        for costs in reversed(self.cost_schedule):
            if costs.effective_date <= trading_date:
                return costs
        return self

    def money(self, amount: Decimal) -> Decimal:
        return amount.quantize(Decimal(1).scaleb(-self.money_decimals), rounding=self.rounding)
