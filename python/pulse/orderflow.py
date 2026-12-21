"""Order flow: buy/sell pressure from the trade tape."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Sequence

from .models import Trade


def classify(trades: Sequence[Trade]) -> list[Trade]:
    """Fill in a missing side by comparing with the previous price (tick rule)."""
    out: list[Trade] = []
    prev_price = trades[0].price if trades else 0.0
    for trade in trades:
        side = trade.side
        if side not in ("buy", "sell"):
            side = "buy" if trade.price >= prev_price else "sell"
        out.append(Trade(time=trade.time, price=trade.price, size=trade.size, side=side))
        prev_price = trade.price
    return out


def large_prints(trades: Sequence[Trade], threshold_notional: float, limit: int = 50) -> list[dict[str, Any]]:
    """Trades with a USD value above the whale threshold, newest first."""
    prints = [
        {
            "time": t.time,
            "price": t.price,
            "size": t.size,
            "side": t.side,
            "notional": t.notional,
        }
        for t in trades
        if t.notional >= threshold_notional
    ]
    prints.sort(key=lambda p: p["time"], reverse=True)
    return prints[:limit]


def order_flow(
    trades: Sequence[Trade],
    bucket_ms: int,
    large_threshold: float = 0.0,
) -> dict[str, Any]:
    """Aggregate trades into buy/sell flow per candle bucket.

    Returns delta (buy - sell volume) per bucket, a cumulative delta series,
    and the largest prints. Buckets with no trades are skipped.
    """
    if not trades:
        return {
            "buckets": [],
            "delta": 0.0,
            "cumulative_delta": 0.0,
            "buy_volume": 0.0,
            "sell_volume": 0.0,
            "buy_ratio": 0.5,
            "delta_series": [],
            "cum_delta_series": [],
            "large_prints": [],
        }

    clean = classify(trades)
    buckets: dict[int, dict[str, float]] = defaultdict(lambda: {"buy": 0.0, "sell": 0.0, "notional_buy": 0.0, "notional_sell": 0.0})
    total_buy = 0.0
    total_sell = 0.0
    for t in clean:
        key = (t.time // bucket_ms) * bucket_ms
        bucket = buckets[key]
        bucket[t.side] += t.size
        bucket["notional_" + t.side] += t.notional
        if t.side == "buy":
            total_buy += t.size
        else:
            total_sell += t.size

    delta_series: list[dict[str, Any]] = []
    cum_delta_series: list[dict[str, Any]] = []
    running = 0.0
    for time in sorted(buckets):
        bucket = buckets[time]
        delta = bucket["buy"] - bucket["sell"]
        running += delta
        delta_series.append(
            {
                "time": time,
                "delta": delta,
                "buy": bucket["buy"],
                "sell": bucket["sell"],
                "notional_buy": bucket["notional_buy"],
                "notional_sell": bucket["notional_sell"],
            }
        )
        cum_delta_series.append({"time": time, "value": running})

    total = total_buy + total_sell
    return {
        "buckets": delta_series,
        "delta": delta_series[-1]["delta"],
        "cumulative_delta": running,
        "buy_volume": total_buy,
        "sell_volume": total_sell,
        "buy_ratio": (total_buy / total) if total > 0 else 0.5,
        "delta_series": delta_series,
        "cum_delta_series": cum_delta_series,
        "large_prints": large_prints(clean, large_threshold) if large_threshold > 0 else [],
    }
