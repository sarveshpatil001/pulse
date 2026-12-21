"""Delta Exchange feed (public market data only: no API key needed).

REST:  GET {rest}/v2/history/candles and /v2/l2orderbook/{symbol}
WS:    public socket, channels "trades" and "ob_updates"

Tested against the India production endpoints on 2026-12-21:
  - history/candles returns {"result": [{time, open, high, low, close, volume}]}
  - WS "trades":    {"type":"trades","sy":"BTCUSD","p":"45573.0","s":1.0,"t":<us>,"r":"m"}
  - WS "ob_updates": {"type":"ob_updates","sy":"BTCUSD","action":"snapshot"|"update","a":[[price,size]],"b":[[price,size]]}
  - WS "snapshot" carries the full book; "update" carries only changed levels
    (size "0" removes a level). We keep a local book and send snapshots to the hub.

Set PULSE_DELTA_TESTNET=1 to use the testnet endpoints. Payload parsing is
defensive: unknown fields are ignored instead of raising.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Optional

from ..config import RESOLUTION_MS, Settings, SymbolConfig
from ..models import Candle, Trade, parse_levels
from .base import Emit, FeedEvent

log = logging.getLogger("pulse.delta")

TOP_LEVELS_TO_HUB = 60


class DeltaFeed:
    name = "delta"

    def __init__(self, symbol_configs: list[SymbolConfig], settings: Settings) -> None:
        self.configs = {cfg.symbol: cfg for cfg in symbol_configs}
        self.symbols = [cfg.symbol for cfg in symbol_configs]
        self.settings = settings
        self._books: dict[str, dict[str, dict[float, float]]] = {
            s: {"bids": {}, "asks": {}} for s in self.symbols
        }
        self._last_price: dict[str, float] = {}

    # ---------------- REST helpers ----------------
    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        import httpx

        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{self.settings.delta_rest}{path}", params=params)
            response.raise_for_status()
            return response.json()

    async def history(self, symbol: str, resolution: str, limit: int) -> list[Candle]:
        if resolution not in RESOLUTION_MS:
            return []
        bucket_ms = RESOLUTION_MS[resolution]
        now_s = int(time.time())
        start_s = now_s - (limit + 5) * bucket_ms // 1000
        try:
            data = await self._get(
                "/v2/history/candles",
                {"symbol": symbol, "resolution": resolution, "start": start_s, "end": now_s},
            )
        except Exception as exc:
            log.warning("Delta history failed for %s %s: %s", symbol, resolution, exc)
            return []
        raw = data.get("result", data.get("candles", [])) if isinstance(data, dict) else data
        if not isinstance(raw, list):
            return []
        candles: dict[int, Candle] = {}
        for item in raw:
            try:
                candle = Candle.from_dict(item)
            except Exception:
                continue
            if candle.close <= 0:
                continue
            candle.time = (candle.time // bucket_ms) * bucket_ms
            candles[candle.time] = candle
        return [candles[t] for t in sorted(candles)][-limit:]

    async def _load_book_snapshot(self, symbol: str) -> None:
        """Seed the local book from REST so updates have a full base."""
        try:
            data = await self._get(f"/v2/l2orderbook/{symbol}", {})
        except Exception as exc:
            log.warning("Delta L2 snapshot failed for %s: %s", symbol, exc)
            return
        payload = data.get("result", data) if isinstance(data, dict) else data
        if not isinstance(payload, dict):
            return
        bids = parse_levels(payload.get("buy", payload.get("bids", [])))
        asks = parse_levels(payload.get("sell", payload.get("asks", [])))
        if bids:
            self._books[symbol]["bids"] = dict(bids)
        if asks:
            self._books[symbol]["asks"] = dict(asks)

    # ---------------- WebSocket ----------------
    async def run(self, emit: Emit) -> None:
        import websockets

        backoff = 1.0
        while True:
            try:
                async with websockets.connect(
                    self.settings.delta_ws_public, ping_interval=20, ping_timeout=20, max_size=4 * 1024 * 1024
                ) as ws:
                    for symbol in self.symbols:
                        await self._load_book_snapshot(symbol)
                    await ws.send(
                        json.dumps(
                            {
                                "type": "subscribe",
                                "payload": {
                                    "channels": [
                                        {"name": "trades", "symbols": self.symbols},
                                        {"name": "ob_updates", "symbols": self.symbols},
                                    ]
                                },
                            }
                        )
                    )
                    backoff = 1.0
                    log.info("Connected to Delta public socket %s", self.settings.delta_ws_public)
                    async for raw in ws:
                        try:
                            message = json.loads(raw)
                        except (ValueError, TypeError):
                            continue
                        for event in self._parse(message):
                            await emit(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Delta socket error: %s. Reconnect in %.0fs", exc, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

    # ---------------- parsing ----------------
    def _parse(self, message: Any) -> list[FeedEvent]:
        if not isinstance(message, dict):
            return []
        msg_type = message.get("type")
        if msg_type == "trades":
            event = self._trade_event(message)
            return [event] if event else []
        if msg_type == "ob_updates":
            event = self._book_update(message)
            return [event] if event else []
        # legacy v1 socket format: {"channel": "all_trades"|"l2_orderbook", "payload": {...}}
        return self._parse_legacy(message)

    def _parse_legacy(self, message: dict[str, Any]) -> list[FeedEvent]:
        channel = message.get("channel") or ""
        name = channel.get("name") if isinstance(channel, dict) else str(channel)
        payload = message.get("payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                return []
        events: list[FeedEvent] = []
        if name in ("all_trades", "trades") and payload is not None:
            items = payload if isinstance(payload, list) else payload.get("trades", [payload])
            if isinstance(items, dict):
                items = [items]
            for item in items:
                event = self._trade_event(item)
                if event:
                    events.append(event)
        elif name in ("ob_l2", "l2_orderbook", "orderbook") and isinstance(payload, dict):
            symbol = self._canonical(str(payload.get("symbol") or ""))
            if symbol:
                bids = sorted(parse_levels(payload.get("buy", payload.get("bids", []))), key=lambda x: -x[0])
                asks = sorted(parse_levels(payload.get("sell", payload.get("asks", []))), key=lambda x: x[0])
                if bids or asks:
                    events.append(
                        {
                            "type": "book",
                            "symbol": symbol,
                            "time": self._to_ms(payload.get("timestamp") or message.get("timestamp")),
                            "bids": bids,
                            "asks": asks,
                        }
                    )
        return events

    def _trade_event(self, item: Any) -> Optional[FeedEvent]:
        if not isinstance(item, dict):
            return None
        symbol = self._canonical(str(item.get("sy") or item.get("symbol") or ""))
        if not symbol:
            return None
        try:
            price = float(item.get("p", item.get("price", 0)))
            size = float(item.get("s", item.get("size", 0)))
        except (TypeError, ValueError):
            return None
        if price <= 0 or size <= 0:
            return None
        # The v2 socket does not state the aggressor side; use the tick rule.
        prev = self._last_price.get(symbol)
        side = "buy" if prev is None or price >= prev else "sell"
        self._last_price[symbol] = price
        stamp = self._to_ms(item.get("t") or item.get("ts") or item.get("timestamp"))
        # Delta trade sizes are in contracts; convert to base units (BTC).
        size *= self.configs[symbol].contract_value
        if size <= 0:
            return None
        return {"type": "trade", "symbol": symbol, "trade": Trade(stamp, price, size, side)}

    def _book_update(self, message: dict[str, Any]) -> Optional[FeedEvent]:
        symbol = self._canonical(str(message.get("sy") or message.get("symbol") or ""))
        if not symbol:
            return None
        book = self._books[symbol]
        contract_value = self.configs[symbol].contract_value
        action = str(message.get("action", "update")).lower()
        if action == "snapshot":
            book["bids"] = {}
            book["asks"] = {}
        for side_key, target in (("b", "bids"), ("a", "asks")):
            for level in message.get(side_key) or []:
                try:
                    price, size = float(level[0]), float(level[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if price <= 0:
                    continue
                if size <= 0:
                    book[target].pop(price, None)
                else:
                    # book sizes are contracts; convert to base units (BTC)
                    book[target][price] = size * contract_value
        bids = sorted(book["bids"].items(), key=lambda x: -x[0])[:TOP_LEVELS_TO_HUB]
        asks = sorted(book["asks"].items(), key=lambda x: x[0])[:TOP_LEVELS_TO_HUB]
        if not bids and not asks:
            return None
        return {
            "type": "book",
            "symbol": symbol,
            "time": self._to_ms(message.get("ts") or message.get("timestamp")),
            "bids": bids,
            "asks": asks,
        }

    @staticmethod
    def _to_ms(value: Any) -> int:
        try:
            stamp = int(float(value))
        except (TypeError, ValueError):
            stamp = int(time.time() * 1000)
        if stamp >= 10**14:  # microseconds (Delta v2 socket)
            stamp //= 1000
        elif stamp < 10**11:  # seconds
            stamp *= 1000
        return stamp

    def _canonical(self, symbol: str) -> str:
        symbol = symbol.upper().strip()
        if symbol in self.configs:
            return symbol
        return ""
