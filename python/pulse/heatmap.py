"""Liquidity heatmap: order book depth over time, plus wall detection."""

from __future__ import annotations

from collections import deque
from statistics import median
from typing import Any, Optional

Levels = list[tuple[float, float]]


class HeatmapBook:
    """Stores recent order book snapshots and turns them into a price/time grid."""

    def __init__(self, tick_size: float, max_snapshots: int = 120) -> None:
        self.tick_size = tick_size if tick_size > 0 else 0.01
        self.snapshots: deque[tuple[int, Levels, Levels]] = deque(maxlen=max_snapshots)

    def add_snapshot(self, time: int, bids: Levels, asks: Levels) -> None:
        if not bids and not asks:
            return
        self.snapshots.append((time, list(bids[:40]), list(asks[:40])))

    def _bucket(self, price: float) -> float:
        return round(round(price / self.tick_size) * self.tick_size, 10)

    def _aggregate(self, levels: Levels) -> dict[float, float]:
        agg: dict[float, float] = {}
        for price, size in levels:
            key = self._bucket(price)
            agg[key] = agg.get(key, 0.0) + size
        return agg

    def walls(
        self,
        snapshot: Optional[tuple[int, Levels, Levels]] = None,
        factor: float = 4.0,
        max_distance_pct: float = 0.02,
    ) -> list[dict[str, Any]]:
        if snapshot is None:
            if not self.snapshots:
                return []
            snapshot = self.snapshots[-1]
        time, bids, asks = snapshot
        if not bids and not asks:
            return []
        best_bid = bids[0][0] if bids else None
        best_ask = asks[0][0] if asks else None
        if best_bid is not None and best_ask is not None:
            mid = (best_bid + best_ask) / 2
        else:
            mid = best_bid if best_bid is not None else best_ask or 0.0

        found: list[dict[str, Any]] = []
        for side, levels in (("bid", bids), ("ask", asks)):
            sizes = [size for _, size in levels[:25]]
            if len(sizes) < 5:
                continue
            typical = median(sizes)
            if typical <= 0:
                continue
            for price, size in levels[:25]:
                if size < typical * factor:
                    continue
                if mid > 0 and abs(price - mid) / mid > max_distance_pct:
                    continue
                found.append(
                    {
                        "time": time,
                        "price": price,
                        "side": side,
                        "size": size,
                        "notional": price * size,
                        "strength": size / typical,
                    }
                )
        found.sort(key=lambda w: w["size"], reverse=True)
        return found

    def grid(self, columns: int = 48, levels: int = 36, band_pct: float = 0.004) -> dict[str, Any]:
        if not self.snapshots or levels <= 0:
            return {"times": [], "rows": [], "walls": [], "max": 0.0}

        snaps = list(self.snapshots)[-columns:]
        last_bids, last_asks = snaps[-1][1], snaps[-1][2]
        if last_bids and last_asks:
            mid = (last_bids[0][0] + last_asks[0][0]) / 2
        elif last_bids:
            mid = last_bids[0][0]
        elif last_asks:
            mid = last_asks[0][0]
        else:
            return {"times": [], "rows": [], "walls": [], "max": 0.0}
        if mid <= 0:
            return {"times": [], "rows": [], "walls": [], "max": 0.0}

        lo = mid * (1.0 - band_pct)
        hi = mid * (1.0 + band_pct)
        step = (hi - lo) / levels

        def bin_index(price: float) -> int:
            idx = int((price - lo) / step)
            if idx < 0:
                return -1
            return idx if idx < levels else -1

        bid_grid = [[0.0] * len(snaps) for _ in range(levels)]
        ask_grid = [[0.0] * len(snaps) for _ in range(levels)]
        max_cell = 0.0
        for col, (_time, bids, asks) in enumerate(snaps):
            for side_levels, target in ((bids, bid_grid), (asks, ask_grid)):
                for price, size in side_levels:
                    idx = bin_index(price)
                    if idx >= 0:
                        target[idx][col] += size
        for grid in (bid_grid, ask_grid):
            for row in grid:
                max_cell = max(max_cell, max(row))

        rows: list[dict[str, Any]] = []
        for i in range(levels):
            price = round(lo + (i + 0.5) * step, 10)
            rows.append(
                {
                    "price": price,
                    "bids": [round(v, 4) for v in bid_grid[i]],
                    "asks": [round(v, 4) for v in ask_grid[i]],
                }
            )

        return {
            "times": [s[0] for s in snaps],
            "rows": rows,
            "walls": self.walls()[:6],
            "max": max_cell,
        }
