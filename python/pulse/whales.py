"""Whale flow: large trades on the tape and optional on-chain transfers."""

from __future__ import annotations

from collections import deque
from typing import Any, Optional

from .models import Trade


class WhaleTracker:
    """Tracks large trades ("prints") for one symbol."""

    def __init__(self, symbol: str, threshold_notional: float, history: int = 60) -> None:
        self.symbol = symbol
        self.threshold = threshold_notional
        self.prints: deque[dict[str, Any]] = deque(maxlen=history)
        self.buy_notional = 0.0
        self.sell_notional = 0.0
        self.count = 0

    def add_trade(self, trade: Trade) -> Optional[dict[str, Any]]:
        if trade.notional < self.threshold:
            return None
        self.count += 1
        if trade.side == "buy":
            self.buy_notional += trade.notional
        else:
            self.sell_notional += trade.notional
        event = {
            "time": trade.time,
            "price": trade.price,
            "size": trade.size,
            "side": trade.side,
            "notional": round(trade.notional, 2),
            "symbol": self.symbol,
            "source": "tape",
        }
        self.prints.appendleft(event)
        return event

    def net_flow(self) -> float:
        """Buy notional minus sell notional, in USD."""
        return self.buy_notional - self.sell_notional

    def snapshot(self, limit: int = 30) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "threshold_notional": self.threshold,
            "count": self.count,
            "net_notional": round(self.net_flow(), 2),
            "buy_notional": round(self.buy_notional, 2),
            "sell_notional": round(self.sell_notional, 2),
            "prints": list(self.prints)[:limit],
        }


def onchain_transfers(api_key: str, min_usd: int = 5_000_000, limit: int = 10) -> dict[str, Any]:
    """Fetch large on-chain transfers from Whale Alert (paid key required).

    Returns {"available": False, "reason": ...} when no key is set or the
    request fails. Never raises.
    """
    if not api_key:
        return {
            "available": False,
            "reason": "Set WHALE_ALERT_API_KEY to include on-chain transfers.",
            "transfers": [],
        }
    try:
        import httpx

        response = httpx.get(
            "https://api.whale-alert.io/v1/transactions",
            params={"api_key": api_key, "min_value": min_usd, "limit": limit},
            timeout=6.0,
        )
        response.raise_for_status()
        data = response.json()
        transfers = []
        for item in data.get("transactions", [])[:limit]:
            transfers.append(
                {
                    "time": int(item.get("timestamp", 0)) * 1000,
                    "blockchain": item.get("blockchain"),
                    "symbol": item.get("symbol"),
                    "amount": item.get("amount_usd"),
                    "from": (item.get("from") or {}).get("owner_type", "unknown"),
                    "to": (item.get("to") or {}).get("owner_type", "unknown"),
                }
            )
        return {"available": True, "reason": None, "transfers": transfers}
    except Exception as exc:  # network or plan error
        return {"available": False, "reason": f"Whale Alert request failed: {exc}", "transfers": []}
