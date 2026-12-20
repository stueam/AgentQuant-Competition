"""Authorized replay views derived from persisted account records."""

import json
from collections import defaultdict
from datetime import date
from heapq import merge
from typing import Iterator

from .contracts import EvaluationResult, ReplayDay, ReplayMarket, ReplayQuote, Run
from .demo import load_dataset
from .demo_catalog import DATASET_ID


def replay_market(result: EvaluationResult, *, include_fixture: bool = False, dataset_id: str = DATASET_ID) -> ReplayMarket:
    if include_fixture:
        dates = {point.trading_date for point in result.equity}
        return ReplayMarket(full_quotes=True, days=tuple(
            ReplayDay(trading_date=day.trading_date, quotes=tuple(
                ReplayQuote(asset_id=row.asset_id, open=row.open, close=row.close, suspended=row.suspended)
                for row in day.market
            ))
            for day in load_dataset(dataset_id).days if day.trading_date in dates
        ))
    # Private dataset replay exposes only prices already present in these results.
    books: dict[date, dict[str, ReplayQuote]] = defaultdict(dict)
    for account in result.accounts:
        for item in account.positions:
            books[account.trading_date][item.asset_id] = ReplayQuote(
                asset_id=item.asset_id, open=None, close=item.mark,
            )
    for trade in result.trades:
        book = books[trade.trading_date]
        current = book.get(trade.asset_id)
        book[trade.asset_id] = ReplayQuote(
            asset_id=trade.asset_id, open=trade.reference_price, close=current.close if current else None,
        )
    return ReplayMarket(full_quotes=False, days=tuple(
        ReplayDay(trading_date=point.trading_date, quotes=tuple(books[point.trading_date].values()))
        for point in result.equity
    ))


def trace_lines(run: Run, result: EvaluationResult) -> Iterator[str]:
    yield json.dumps({"type": "RUN", **run.model_dump(mode="json")}, ensure_ascii=False) + "\n"
    if result.input_window is not None:
        yield json.dumps({"type": "INPUT_WINDOW", **result.input_window.model_dump(mode="json")}, ensure_ascii=False) + "\n"
    # Each persisted collection is already chronological. Stream without duplicating the factor snapshots.
    sections = (
        ("ADJUSTMENT", result.adjustments), ("FINANCING", result.financing), ("TRADE", result.trades),
        ("ORDER_SHORTFALL", result.order_shortfalls), ("ACCOUNT", result.accounts),
        ("EQUITY", result.equity), ("DECISION", result.decisions),
    )

    def lines(kind, items):
        for item in items:
            yield item.trading_date, {"type": kind, **item.model_dump(mode="json")}

    for _, record in merge(*(lines(kind, items) for kind, items in sections), key=lambda item: item[0]):
        yield json.dumps(record, ensure_ascii=False) + "\n"
