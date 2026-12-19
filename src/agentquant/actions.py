"""Normalized corporate actions. Inputs must be confirmed by the dataset producer."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from .sdk import Contract

NonNegativeAmount = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]


class CorporateAction(Contract):
    id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    asset_id: str
    kind: Literal["cash_dividend", "share_change", "cash_settlement"]
    effective_date: date
    record_date: date | None = None
    payment_date: date | None = None
    tradable_date: date | None = None
    # Dividend amounts are per record-date share; settlement price per current share.
    cash_per_share: NonNegativeAmount = Decimal("0")
    net_cash_per_share: NonNegativeAmount | None = None
    share_multiplier: Annotated[Decimal, Field(gt=0, allow_inf_nan=False)] = Decimal("1")

    @model_validator(mode="after")
    def check_event(self) -> "CorporateAction":
        if self.kind == "cash_settlement" and "cash_per_share" not in self.model_fields_set:
            raise ValueError("cash settlement requires an explicitly confirmed cash_per_share, including zero")
        if self.kind in ("cash_dividend", "share_change"):
            if self.record_date is None or self.record_date >= self.effective_date:
                raise ValueError("dividends/share changes require an earlier record_date")
        elif self.record_date is not None:
            raise ValueError("cash settlement uses the holdings on its effective_date")
        if self.kind == "share_change":
            self._check_share_change()
        else:
            self._check_cash_event()
        return self

    def _check_share_change(self) -> None:
        if self.share_multiplier == 1 or self.cash_per_share or self.net_cash_per_share is not None:
            raise ValueError("share change requires a multiplier and no cash amounts")
        if self.payment_date is not None:
            raise ValueError("share change uses tradable_date, not payment_date")
        if self.tradable_date is not None and self.tradable_date < self.effective_date:
            raise ValueError("tradable_date must not precede effective_date")
        if self.share_multiplier < 1 and self.tradable_date not in (None, self.effective_date):
            raise ValueError("reverse splits with delayed tradability are unsupported")

    def _check_cash_event(self) -> None:
        if self.share_multiplier != 1 or self.tradable_date is not None:
            raise ValueError("cash events cannot contain share-change fields")
        if self.payment_date is not None and self.payment_date < self.effective_date:
            raise ValueError("payment_date must not precede effective_date")
        if self.net_cash_per_share is not None and self.net_cash_per_share > self.cash_per_share:
            raise ValueError("net cash must not exceed gross cash")
        if self.kind == "cash_dividend" and self.cash_per_share == 0:
            raise ValueError("cash dividend must be positive")
