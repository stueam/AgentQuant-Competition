"""Edit the callback-day plan, zip with manifest.json, and upload as a strategy.

Commands execute at the next session's open. Repayment never sells stock by
itself: lower the target weights in the same decision to release cash.
"""
from decimal import Decimal
from agentquant.sdk import Borrow, Keep, Repay, RepayAll, Target, Weight

# day -> (target exposure in bps or None to KEEP, funding action, amount)
PLAN = {
    0: (12000, "BORROW", "20000.00"),
    1: (10000, "REPAY", "5000.00"),
    2: (None, "REPAY_ALL", None),
}


def initialize(context):
    global callback_day
    callback_day = -1


def on_day(snapshot):
    global callback_day
    callback_day += 1
    if not snapshot.financing_enabled:
        return Keep()
    planned = PLAN.get(callback_day)
    if planned is None:
        return Keep(financing_mode="manual")
    exposure, action, amount = planned
    request = Borrow(amount=Decimal(amount)) if action == "BORROW" else (
        Repay(amount=Decimal(amount)) if action == "REPAY" else RepayAll())
    if exposure is None or not snapshot.eligible_assets:
        return Keep(financing_mode="manual", financing=request)
    return Target(financing_mode="manual", financing=request,
                  weights=(Weight(asset_id=snapshot.eligible_assets[0], weight_bps=exposure),))
