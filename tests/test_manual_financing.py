from decimal import Decimal
import importlib.util
from pathlib import Path
from zipfile import ZipFile

import pytest
from pydantic import TypeAdapter, ValidationError

from agentquant.evaluator import StrategyDecisionError, evaluate
from agentquant.sdk import Borrow, Decision, Keep, Repay, RepayAll, Target, Weight
from test_financing import dataset, row, rules


class Planned:
    def __init__(self, *decisions):
        self.decisions = iter(decisions)
        self.snapshots = []
    def initialize(self, context):
        pass
    def on_day(self, snapshot):
        self.snapshots.append(snapshot)
        return next(self.decisions, Keep())


def financed_target(weight=12000, request=None, mode=None):
    return Target(weights=(Weight(asset_id='A001', weight_bps=weight),), financing=request, financing_mode=mode)


def test_borrowing_can_hold_cash_and_persists_without_repeating_request():
    strategy = Planned(Keep(financing=Borrow(amount='20000')), Keep())
    result = evaluate(dataset(row(), row(), row()), strategy, rules())
    assert result.accounts[1].cash == 120000
    assert result.accounts[-1].loan_principal == 20000
    assert result.accounts[-1].financing_mode == 'manual'
    assert result.metrics.total_interest == Decimal('8.77')
    assert len([event for event in result.financing if event.kind == 'BORROW']) == 1
    assert strategy.snapshots[0].available_credit == 50000
    assert strategy.snapshots[1].financing_mode == 'manual'


def test_same_decision_borrows_then_buys_only_requested_cash():
    result = evaluate(dataset(row(), row()), Planned(financed_target(15000, Borrow(amount='20000'))), rules())
    assert result.trades[0].shares == 12000
    assert result.metrics.final_debt == Decimal('20004.38')
    assert result.order_shortfalls[0].reason == 'INSUFFICIENT_CASH'


def test_manual_mode_never_implicitly_borrows():
    result = evaluate(dataset(row(), row()), Planned(financed_target(15000, mode='manual')), rules())
    assert result.trades[0].shares == 10000
    assert result.metrics.final_debt == 0


def test_selling_and_repaying_exact_amount_leaves_remaining_debt():
    strategy = Planned(financed_target(request=Borrow(amount='20000')),
                       Target(weights=(), financing=Repay(amount='5000')))
    result = evaluate(dataset(row(), row(), row()), strategy, rules(annual_interest_rate=0))
    assert result.accounts[-1].cash == 115000
    assert result.accounts[-1].loan_principal == 15000
    assert result.accounts[-1].positions == ()
    event = next(event for event in result.financing if event.kind == 'REPAY')
    assert event.source == 'STRATEGY' and event.executed_amount == 5000


def test_repayment_pays_interest_first_then_principal():
    result = evaluate(dataset(row(), row(), row()), Planned(Keep(financing=Borrow(amount='20000')),
                      Keep(financing=Repay(amount='5000'))), rules())
    event = next(event for event in result.financing if event.kind == 'REPAY')
    assert event.interest_delta == Decimal('-4.38')
    assert event.principal_delta == Decimal('-4995.62')
    assert event.executed_amount == 5000


def test_repay_all_is_limited_by_available_cash_and_does_not_sell_stock():
    result = evaluate(dataset(row(), row(), row()), Planned(financed_target(request=Borrow(amount='20000')),
                      Keep(financing=RepayAll())), rules(annual_interest_rate=0))
    event = next(event for event in result.financing if event.kind == 'REPAY')
    assert event.status == 'REJECTED' and event.reason == 'INSUFFICIENT_CASH'
    assert result.accounts[-1].loan_principal == 20000
    assert len(result.trades) == 1


def test_partial_repayment_and_repay_all_clear_remaining_debt():
    result = evaluate(dataset(row(), row(), row(), row()), Planned(Keep(financing=Borrow(amount='20000')),
                      Keep(financing=Repay(amount='5000')), Keep(financing=RepayAll())), rules(annual_interest_rate=0))
    assert result.accounts[2].loan_principal == 15000
    assert result.metrics.final_debt == 0
    assert result.accounts[-1].cash == 100000


def test_credit_limit_applies_to_cash_borrowing_and_cannot_be_stacked():
    result = evaluate(dataset(row(), row(), row()), Planned(Keep(financing=Borrow(amount='70000')),
                      Keep(financing=Borrow(amount='10000'))), rules(annual_interest_rate=0))
    events = [event for event in result.financing if event.kind == 'BORROW']
    assert (events[0].status, events[0].executed_amount) == ('PARTIAL', 50000)
    assert (events[1].status, events[1].executed_amount) == ('REJECTED', 0)
    assert [event.reason for event in events] == ['CREDIT_LIMIT', 'CREDIT_LIMIT']
    assert result.accounts[-1].cash == 150000
    assert result.accounts[-1].available_credit == 0


def test_repayment_exceeding_debt_distinguishes_partial_fill_from_rejection():
    strategy = Planned(Keep(financing=Borrow(amount='1000')), Keep(financing=Repay(amount='1500')),
                       Keep(financing=Repay(amount='500')))
    result = evaluate(dataset(row(), row(), row(), row()), strategy, rules(annual_interest_rate=0))
    assert [(event.kind, event.status, event.executed_amount, event.reason) for event in result.financing
            if event.kind in ('BORROW', 'REPAY')] == [
        ('BORROW', 'FILLED', 1000, None),
        ('REPAY', 'PARTIAL', 1000, 'NO_DEBT'),
        ('REPAY', 'REJECTED', 0, 'NO_DEBT'),
    ]
    assert result.accounts[-1].cash == 100000
    assert result.metrics.final_debt == 0


def test_return_to_auto_sweeps_cash_and_clears_debt():
    result = evaluate(dataset(row(), row(), row()), Planned(Keep(financing=Borrow(amount='20000')),
                      Keep(financing_mode='auto')), rules(annual_interest_rate=0))
    assert result.accounts[-1].financing_mode == 'auto'
    assert result.metrics.final_debt == 0


def test_repayment_partial_fill_expires_without_repeating():
    result = evaluate(dataset(row(), row(), row(), row(), row()), Planned(Keep(financing=Borrow(amount='20000')),
                      financed_target(11000), Keep(financing=Repay(amount='15000'))), rules(annual_interest_rate=0))
    events = [event for event in result.financing if event.kind == 'REPAY']
    assert len(events) == 1
    assert (events[0].status, events[0].executed_amount, events[0].reason) == ('PARTIAL', 10000, 'INSUFFICIENT_CASH')
    assert result.metrics.final_debt == 10000


def test_open_gap_cancels_voluntary_borrow_but_keeps_forced_actions():
    result = evaluate(dataset(row(), row(), row('2')), Planned(financed_target(request=Borrow(amount='20000')),
                      Keep(financing=Borrow(amount='10000'))), rules(annual_interest_rate=0))
    blocked = [event for event in result.financing if event.kind == 'BORROW'][-1]
    assert blocked.status == 'REJECTED' and blocked.reason == 'RISK_CONTROL'
    assert result.trades[-1].source == 'RISK_CONTROL'
    assert any(event.kind == 'REPAY' and event.source == 'RISK_CONTROL' for event in result.financing)


def test_manual_mode_cannot_avoid_bankruptcy():
    result = evaluate(dataset(row(), row(), row('1')), Planned(financed_target(request=Borrow(amount='20000'))), rules(annual_interest_rate=0))
    assert result.metrics.bankrupt
    assert result.metrics.final_equity == -8000
    assert result.metrics.final_debt == 8000


@pytest.mark.parametrize('amount', ['0', '-1', 'NaN', 'Infinity', '1.001', '1000000000001'])
def test_invalid_amounts_are_rejected(amount):
    with pytest.raises(ValidationError):
        Borrow(amount=amount)


def test_json_contract_and_cash_account_rejecting_finance_instructions():
    decision = TypeAdapter(Decision).validate_python({'action': 'KEEP', 'financing': {'action': 'REPAY_ALL'}})
    assert isinstance(decision.financing, RepayAll)
    with pytest.raises(StrategyDecisionError):
        evaluate(dataset(row(), row()), Planned(Keep(financing=Borrow(amount='100'))),
                 rules(financing_enabled=False, execution_model='next_open_sequential', max_weight_bps=10000))


def test_downloadable_example_uses_the_actual_protocol():
    root = Path(__file__).resolve().parents[1]
    path = root/'entrants/manual-financing/strategy.py'
    spec = importlib.util.spec_from_file_location('manual_financing_sample', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    class Sample:
        initialize = staticmethod(module.initialize)
        on_day = staticmethod(module.on_day)
    result = evaluate(dataset(row(), row(), row(), row()), Sample(), rules())
    assert any(event.source == 'STRATEGY' and event.kind == 'BORROW' for event in result.financing)
    with ZipFile(root/'entrants/agentquant-manual-financing-v1.zip') as archive:
        assert archive.read('strategy.py').decode().replace('\r\n', '\n') == path.read_text(encoding='utf-8')


@pytest.mark.parametrize('repayment,weight,debt', [(RepayAll(), 5000, 0), (Repay(amount='10000'), 5500, 10000)])
def test_rebalancing_repays_once_between_sale_and_multiple_buys(repayment, weight, debt):
    data = dataset(row(), row(), row())
    market = tuple(data.days[0].market[0].model_copy(update={'asset_id': asset}) for asset in ('C', 'A001', 'B'))
    data = data.model_copy(update={'days': tuple(day.model_copy(update={'market': market}) for day in data.days)})
    strategy = Planned(
        financed_target(request=Borrow(amount='20000')),
        Target(weights=tuple(Weight(asset_id=asset, weight_bps=weight) for asset in ('C', 'B')), financing=repayment),
    )
    result = evaluate(data, strategy, rules(annual_interest_rate=0))
    assert result.accounts[1].cash == 0
    assert [(trade.asset_id, trade.side, trade.shares) for trade in result.trades[1:]] == [
        ('A001', 'SELL', 12000), ('B', 'BUY', weight), ('C', 'BUY', weight),
    ]
    assert [event.executed_amount for event in result.financing if event.kind == 'REPAY'] == [20000 - debt]
    assert result.accounts[-1].cash == 0
    assert result.metrics.final_debt == debt
    assert result.order_shortfalls == ()
