"""Demo feed: synthetic random-walk prices for offline testing."""

from __future__ import annotations

import asyncio
import math
import random
import time
from typing import Any

from ..config import RESOLUTION_MS, Settings, SymbolConfig
from ..models import Candle, Trade
from .base import Emit


class DemoFeed:
    name = "demo"

    def __init__(self, symbol_configs: list[SymbolConfig], settings: Settings) -> None:
        self.configs = {cfg.symbol: cfg for cfg in symbol_configs}
        self.symbols = [cfg.symbol for cfg in symbol_configs]
        self.settings = settings
        self._prices: dict[str, float] = {cfg.symbol: cfg.start_price for cfg in symbol_configs}
        self._books: dict[str, tuple[list, list]] = {}

    async def history(self, symbol: str, resolution: str, limit: int) -> list[Candle]:
        cfg = self.configs[symbol]
        now = int(time.time() * 1000)
        bucket_ms = RESOLUTION_MS.get(resolution, 60_000)
        price = cfg.start_price
        candles: list[Candle] = []
        for i in range(limit, 0, -1):
            stamp = now - i * bucket_ms
            drift = random.uniform(-0.0008, 0.0008)
            price = price * (1 + drift)
            high = price * (1 + random.uniform(0, 0.0015))
            low = price * (1 - random.uniform(0, 0.0015))
            open_ = price * (1 + random.uniform(-0.001, 0.001))
            volume = random.uniform(0.5, 3.0)
            candles.append(Candle(stamp, open_, high, low, price, volume))
        return candles

    async def run(self, emit: Emit) -> None:
        while True:
            for symbol in self.symbols:
                cfg = self.configs[symbol]
                price = self._prices[symbol]
                drift = random.uniform(-0.0003, 0.0003)
                new_price = price * (1 + drift)
                self._prices[symbol] = new_price
                size = random.uniform(0.1, 2.0)
                side = "buy" if new_price >= price else "sell"
                stamp = int(time.time() * 1000)
                await emit({"type": "trade", "symbol": symbol, "trade": Trade(stamp, round(new_price, cfg.price_decimals), size, side)})
                # synthetic book
                spread = cfg.tick_size * 2
                bids = [(round(new_price - spread / 2 - i * cfg.tick_size, cfg.price_decimals), round(random.uniform(0.5, 5.0), 2)) for i in range(12)]
                asks = [(round(new_price + spread / 2 + i * cfg.tick_size, cfg.price_decimals), round(random.uniform(0.5, 5.0), 2)) for i in range(12)]
                await emit({"type": "book", "symbol": symbol, "time": stamp, "bids": bids, "asks": asks})
            await asyncio.sleep(0.5)
