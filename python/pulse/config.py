"""Config: symbols, thresholds, defaults."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SymbolConfig:
    symbol: str
    pip_size: float
    threshold_notional: float
    bucket_ms: int


SYMBOLS = {
    "XAUUSD": SymbolConfig("XAUUSD", 0.01, 100_000.0, 60_000),
    "BTCUSD": SymbolConfig("BTCUSD", 1.0, 250_000.0, 60_000),
}

DEFAULT_SYMBOL = "XAUUSD"
DEFAULT_TIMEFRAME = "1m"
HISTORY_LIMIT = 500
HEATMAP_TICK_SIZE = 0.5
WHALE_THRESHOLD_USD = 100_000.0
