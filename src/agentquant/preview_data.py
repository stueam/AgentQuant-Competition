"""Deterministic artificial annual data for exercising the public demo UI."""

import json
from datetime import date, timedelta
from functools import lru_cache
from math import cos, sin


@lru_cache(maxsize=1)
def year_dataset_bytes() -> bytes:
    days = []
    current = date(2025, 1, 1)
    previous = [12.0, 22.0, 35.0]
    while current <= date(2025, 12, 31):
        if current.weekday() < 5:
            index = len(days)
            market, factors = [], []
            for asset_index in range(3):
                asset = f"A00{asset_index + 1}"
                opening = previous[asset_index] * (1 + .003 * sin(index * .8 + asset_index))
                close = opening * (1 + .012 * sin(index * .31 + asset_index * 1.8) + .001)
                previous[asset_index] = close
                market.append({"asset_id": asset, "open": f"{opening:.2f}", "close": f"{close:.2f}"})
                factors.append({"asset_id": asset, "available_at": f"{current}T15:50:00+08:00", "values": {"f001": cos(index * .28 + asset_index * 2.1)}})
            days.append({"trading_date": str(current), "decision_at": f"{current}T16:00:00+08:00", "market": market, "factors": factors})
        current += timedelta(days=1)
    return json.dumps({"schema_version": "1", "id": "synthetic-year-v1", "days": days}, separators=(",", ":")).encode()
