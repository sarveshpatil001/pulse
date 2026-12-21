"""MetaTrader 5 feed: live ticks, candles and Market Depth for XAUUSD.

The MetaTrader5 Python package only works on Windows, next to a running
MT5 terminal that is logged into a broker account. Import is lazy so the
rest of the app runs on any platform. Polling is used because the Python
package has no tick callback.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from ..config import RESOLUTION_MS, SymbolConfig
from ..models import Candle, Trade, parse_levels
from .base import Emit, FeedEvent

log = logging.getLogger("pulse.mt5")

TF_MAP = {
    "1m": "TIMEFRAME_M1",
    "3m": "TIMEFRAME_M3",
    "5m": "TIMEFRAME_M5",
    "15m": "TIMEFRAME_M15",
    "30m": "TIMEFRAME_M30",
    "1h": "TIMEFRAME_H1",
    "2h": "TIMEFRAME_H2",
    "4h": "TIMEFRAME_H4",
    "1d": "TIMEFRAME_D1",
}


class MT5Feed:
    name = "mt5"

    def __init__(self, symbol_configs: list[SymbolConfig], poll_seconds: float = 0.4) -> None:
        try:
            import MetaTrader5 as mt5  # type: ignore
        except Exception as exc:
            raise RuntimeError("MetaTrader5 package is not installed or not supported on this system") from exc
        self.mt5 = mt5
        self.configs = {cfg.symbol: cfg for cfg in symbol_configs}
        self.symbols = [cfg.symbol for cfg in symbol_configs]
        self.poll_seconds = poll_seconds
        self._last_tick_ms: dict[str, int] = {symbol: int(time.time() * 1000) for symbol in self.symbols}
        self._books_added: set[str] = set()
        if not mt5.initialize():
            raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
        for symbol in self.symbols:
            mt5.symbol_select(symbol, True)

    async def history(self, symbol: str, resolution: str, limit: int) -> list[Candle]:
        tf_name = TF_MAP.get(resolution)
        if tf_name is None:
            return []
        mt5 = self.mt5
        timeframe = getattr(mt5, tf_name, None)
        if timeframe is None:
            return []

        def fetch() -> list[Candle]:
            rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, limit)
            if rates is None:
                return []
            out = []
            for row in rates:
                try:
                    out.append(
                        Candle(
                            time=int(row["time"]) * 1000,
                            open=float(row["open"]),
                            high=float(row["high"]),
                            low=float(row["low"]),
                            close=float(row["close"]),
                            volume=float(row["tick_volume"]),
                        )
                    )
                except Exception:
                    continue
            return out

        return await asyncio.to_thread(fetch)

    async def run(self, emit: Emit) -> None:
        while True:
            try:
                for symbol in self.symbols:
                    await self._poll_symbol(symbol, emit)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("MT5 poll error: %s", exc)
            await asyncio.sleep(self.poll_seconds)

    async def _poll_symbol(self, symbol: str, emit: Emit) -> None:
        mt5 = self.mt5
        cfg = self.configs[symbol]
        since = self._last_tick_ms.get(symbol, int(time.time() * 1000) - 1000)

        def pull() -> tuple[list[Any], Any]:
            ticks = mt5.copy_ticks_from(symbol, since, 500, mt5.COPY_TICKS_ALL)
            book = None
            if symbol not in self._books_added:
                if mt5.market_book_add(symbol):
                    self._books_added.add(symbol)
            if symbol in self._books_added:
                book = mt5.market_book_get(symbol)
            return (list(ticks) if ticks is not None else []), book

        ticks, book = await asyncio.to_thread(pull)
        prev_price: Optional[float] = None
        for tick in ticks:
            try:
                stamp_ms = int(tick["time_msc"] if "time_msc" in tick.dtype.names else tick["time"] * 1000)
                last = float(tick["last"]) if "last" in tick.dtype.names else 0.0
                volume = float(tick["volume"]) if "volume" in tick.dtype.names else 0.0
                bid = float(tick["bid"]) if "bid" in tick.dtype.names else 0.0
                ask = float(tick["ask"]) if "ask" in tick.dtype.names else 0.0
            except Exception:
                continue
            if stamp_ms <= self._last_tick_ms.get(symbol, 0):
                continue
            self._last_tick_ms[symbol] = stamp_ms
            if last > 0 and volume > 0:
                price, size = last, volume
            elif bid > 0 and ask > 0:
                price, size = (bid + ask) / 2, 1.0
            else:
                continue
            side = "buy" if prev_price is None or price >= prev_price else "sell"
            prev_price = price
            await emit({"type": "trade", "symbol": symbol, "trade": Trade(stamp_ms, round(price, cfg.price_decimals), size, side)})

        if book is not None and len(book) > 0:
            bids: list[tuple[float, float]] = []
            asks: list[tuple[float, float]] = []
            buy_flag = getattr(mt5, "BOOK_TYPE_BUY", 1)
            for entry in book:
                try:
                    price = float(entry["price"])
                    volume = float(entry["volume"])
                    flag = int(entry["type"])
                except Exception:
                    continue
                if price <= 0 or volume <= 0:
                    continue
                if flag == buy_flag:
                    bids.append((price, volume))
                else:
                    asks.append((price, volume))
            bids.sort(key=lambda x: -x[0])
            asks.sort(key=lambda x: x[0])
            if bids or asks:
                await emit({"type": "book", "symbol": symbol, "time": int(time.time() * 1000), "bids": bids, "asks": asks})

    def close(self) -> None:
        try:
            self.mt5.shutdown()
        except Exception:
            pass
