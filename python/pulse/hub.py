"""Market hub: keeps live state per symbol and builds views for clients."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from . import indicators
from .ai import AISummary
from .config import FLOW_BUCKET_MS, RESOLUTION_MS, Settings, SymbolConfig, normalize_resolution
from .heatmap import HeatmapBook
from .models import Candle, OrderBook, Trade
from .orderflow import order_flow
from .signals import SignalEngine
from .voice import parse_command
from .whales import WhaleTracker

log = logging.getLogger("pulse.hub")


@dataclass
class SymbolState:
    cfg: SymbolConfig
    settings: Settings
    candles: dict[str, deque[Candle]]
    book: OrderBook = field(default_factory=OrderBook)
    heatmap: Optional[HeatmapBook] = None
    trades: deque[Trade] = field(default_factory=deque)
    whales: Optional[WhaleTracker] = None
    last_snapshot_ms: int = 0
    last_tick_emit: float = 0.0
    prev_bias: str = "neutral"
    last_whale_alert_ms: int = 0
    version: int = 0

    def __post_init__(self) -> None:
        self.heatmap = HeatmapBook(self.cfg.tick_size, max_snapshots=160)
        self.trades = deque(maxlen=self.settings.flow_trades)
        self.whales = WhaleTracker(self.cfg.symbol, self.cfg.whale_notional, self.settings.whale_history)


class MarketHub:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.states: dict[str, SymbolState] = {
            symbol: SymbolState(
                cfg=cfg,
                settings=settings,
                candles={res: deque(maxlen=settings.max_candles) for res in settings.resolutions},
            )
            for symbol, cfg in settings.symbols.items()
        }
        self.alerts: deque[dict[str, Any]] = deque(maxlen=100)
        self.alert_rules: list[dict[str, Any]] = []
        self._alert_seq = 0
        self._listeners: list[Callable[[dict[str, Any]], Awaitable[None]]] = []
        self._tasks: list[asyncio.Task[Any]] = []
        self.feed_notes: dict[str, str] = {}
        self.feed_name: dict[str, str] = {}
        self.signal_engine = SignalEngine()
        self.ai = AISummary(settings.llm_api_key, settings.llm_base_url, settings.llm_model)
        self._view_cache: dict[tuple[str, str, int], dict[str, Any]] = {}
        self._running = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def add_listener(self, fn: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        self._listeners.append(fn)

    async def notify(self, message: dict[str, Any]) -> None:
        for listener in list(self._listeners):
            try:
                await listener(message)
            except Exception as exc:  # a dead client must not stop the hub
                log.debug("listener error: %s", exc)

    async def start(self, feeds: list[Any], notes: dict[str, str] | None = None) -> None:
        """Seed history, then start every feed and the periodic check loop."""
        self.feed_notes = notes or {}
        for feed in feeds:
            for symbol in getattr(feed, "symbols", []):
                if symbol not in self.states:
                    continue
                self.feed_name[symbol] = feed.name
                for resolution in self.settings.resolutions:
                    try:
                        history = await feed.history(symbol, resolution, self.settings.history_bars)
                    except Exception as exc:
                        log.warning("history failed %s %s: %s", symbol, resolution, exc)
                        history = []
                    if history:
                        state = self.states[symbol]
                        state.candles[resolution] = deque(history[-self.settings.max_candles :], maxlen=self.settings.max_candles)
        self._running = True
        for feed in feeds:
            self._tasks.append(asyncio.create_task(self._run_feed(feed)))
        self._tasks.append(asyncio.create_task(self._bias_watch()))

    async def stop(self) -> None:
        self._running = False
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()

    async def _run_feed(self, feed: Any) -> None:
        while self._running:
            try:
                await feed.run(self.on_event)
                log.warning("Feed %s stopped unexpectedly; restarting", feed.name)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("Feed %s crashed: %s", feed.name, exc)
            await asyncio.sleep(2.0)

    async def _bias_watch(self) -> None:
        """Raise an alert when the 5m bias flips to a new direction."""
        while self._running:
            await asyncio.sleep(5.0)
            for symbol, state in self.states.items():
                if "5m" not in state.candles or not state.candles["5m"]:
                    continue
                try:
                    view = self.view(symbol, "5m")
                except Exception:
                    continue
                bias = view["signal"]["bias"]
                if bias != state.prev_bias:
                    if state.prev_bias != "neutral" and bias != "neutral":
                        await self._push_alert(
                            {
                                "symbol": symbol,
                                "kind": "bias",
                                "severity": "medium",
                                "title": f"{symbol} bias flipped to {bias}",
                                "message": SignalEngine.plain_summary(symbol, view["signal"], state.cfg.price_decimals),
                                "price": view["ticker"]["price"],
                            }
                        )
                    state.prev_bias = bias

    # ------------------------------------------------------------------
    # live events
    # ------------------------------------------------------------------
    async def on_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        symbol = event.get("symbol")
        state = self.states.get(symbol)
        if state is None:
            return
        if kind == "trade":
            await self._on_trade(state, event["trade"])
        elif kind == "book":
            self._on_book(state, event)

    async def _on_trade(self, state: SymbolState, trade: Trade) -> None:
        state.trades.append(trade)
        state.version += 1
        stamp = trade.time if trade.time > 0 else int(time.time() * 1000)

        for resolution, candles in state.candles.items():
            bucket_ms = RESOLUTION_MS[resolution]
            bucket = (stamp // bucket_ms) * bucket_ms
            if not candles:
                candles.append(Candle(bucket, trade.price, trade.price, trade.price, trade.price, trade.size))
                continue
            last = candles[-1]
            if bucket > last.time:
                candles.append(Candle(bucket, trade.price, trade.price, trade.price, trade.price, trade.size))
            elif bucket == last.time:
                last.high = max(last.high, trade.price)
                last.low = min(last.low, trade.price)
                last.close = trade.price
                last.volume += trade.size

        whale_event = state.whales.add_trade(trade) if state.whales else None
        if whale_event:
            await self._push_alert(
                {
                    "symbol": state.cfg.symbol,
                    "kind": "whale",
                    "severity": "high" if whale_event["notional"] >= state.cfg.whale_notional * 2.5 else "medium",
                    "title": f"Whale {whale_event['side']} print on {state.cfg.symbol}",
                    "message": f"{whale_event['size']:.3f} units at {whale_event['price']:.{state.cfg.price_decimals}f} (${whale_event['notional']:,.0f}).",
                    "price": whale_event["price"],
                }
            )

        for alert in self._check_price_alerts(state, trade.price):
            await self._push_alert(alert)

        # throttled lightweight tick for connected clients
        loop_time = asyncio.get_running_loop().time()
        if loop_time - state.last_tick_emit >= self.settings.tick_ms / 1000.0:
            state.last_tick_emit = loop_time
            await self.notify(self.tick(state.cfg.symbol))

    def _on_book(self, state: SymbolState, event: dict[str, Any]) -> None:
        stamp = int(event.get("time") or time.time() * 1000)
        bids = list(event.get("bids") or [])
        asks = list(event.get("asks") or [])
        if not bids and not asks:
            return
        bids.sort(key=lambda x: -x[0])
        asks.sort(key=lambda x: x[0])
        state.book = OrderBook(bids=bids, asks=asks, time=stamp)
        state.version += 1
        if state.heatmap and (stamp - state.last_snapshot_ms >= self.settings.heatmap_interval_ms or state.last_snapshot_ms == 0):
            state.last_snapshot_ms = stamp
            state.heatmap.add_snapshot(stamp, bids, asks)

    # ------------------------------------------------------------------
    # alerts
    # ------------------------------------------------------------------
    def add_alert_rule(self, symbol: str, price: float, direction: str = "auto") -> dict[str, Any]:
        state = self.states[symbol]
        current = self.tick(symbol).get("price") or state.cfg.start_price
        if direction not in ("above", "below"):
            direction = "above" if price >= current else "below"
        self._alert_seq += 1
        rule = {"id": self._alert_seq, "symbol": symbol, "price": price, "direction": direction, "active": True, "created_at": int(time.time() * 1000)}
        self.alert_rules.append(rule)
        return rule

    def _check_price_alerts(self, state: SymbolState, price: float) -> list[dict[str, Any]]:
        fired: list[dict[str, Any]] = []
        for rule in self.alert_rules:
            if not rule["active"] or rule["symbol"] != state.cfg.symbol:
                continue
            hit = (rule["direction"] == "above" and price >= rule["price"]) or (rule["direction"] == "below" and price <= rule["price"])
            if hit:
                rule["active"] = False
                fired.append(
                    {
                        "symbol": state.cfg.symbol,
                        "kind": "price",
                        "severity": "high",
                        "title": f"{state.cfg.symbol} crossed {rule['direction']} {rule['price']:g}",
                        "message": f"Price is now {price:.{state.cfg.price_decimals}f}.",
                        "price": price,
                    }
                )
        return fired

    async def _push_alert(self, alert: dict[str, Any]) -> None:
        alert = {"type": "alert", "time": int(time.time() * 1000), **alert}
        alert["speak"] = f"{alert['title']}. {alert['message']}"
        self.alerts.append(alert)
        await self.notify(alert)

    # ------------------------------------------------------------------
    # views
    # ------------------------------------------------------------------
    def tick(self, symbol: str) -> dict[str, Any]:
        state = self.states[symbol]
        price = None
        for resolution in ("1m", "5m", "15m", "1h"):
            candles = state.candles.get(resolution)
            if candles:
                price = candles[-1].close
        if price is None:
            price = state.cfg.start_price
        bid = state.book.best_bid if state.book.best_bid is not None else price
        ask = state.book.best_ask if state.book.best_ask is not None else price
        return {
            "type": "tick",
            "symbol": symbol,
            "time": int(time.time() * 1000),
            "price": round(price, state.cfg.price_decimals),
            "bid": round(bid, state.cfg.price_decimals),
            "ask": round(ask, state.cfg.price_decimals),
        }

    def view(self, symbol: str, resolution: str) -> dict[str, Any]:
        state = self.states[symbol]
        if resolution not in state.candles:
            resolution = self.settings.resolutions[0]
        cache_key = (symbol, resolution, state.version)
        cached = self._view_cache.get((symbol, resolution))
        if cached and cached.get("_version") == state.version:
            return cached

        decimals = state.cfg.price_decimals
        bucket_ms = RESOLUTION_MS[resolution]
        all_candles = list(state.candles[resolution])
        if not all_candles:
            empty = self._empty_view(state, resolution)
            empty["_version"] = state.version
            self._view_cache[(symbol, resolution)] = empty
            return empty

        visible = min(self.settings.view_candles, len(all_candles))
        offset = len(all_candles) - visible

        ind_full = indicators.compute(all_candles)
        ind_series = {
            name: indicators.round_series(values[offset:], 4 if name not in ("ema20", "ema50", "ema200", "vwap", "bb_middle", "bb_upper", "bb_lower") else 4)
            for name, values in ind_full["series"].items()
        }

        trades = list(state.trades)
        flow_full = order_flow(trades, bucket_ms, large_threshold=state.cfg.whale_notional)
        # Display flow uses a finer bucket than the candle so the panel has bars.
        flow_bucket = FLOW_BUCKET_MS.get(resolution, bucket_ms)
        flow_display = flow_full if flow_bucket == bucket_ms else order_flow(trades, flow_bucket)
        flow = {
            "bucket_ms": flow_bucket,
            "delta_series": flow_display["delta_series"][-120:],
            "cum_delta_series": flow_display["cum_delta_series"][-120:],
            "large_prints": flow_full["large_prints"][:30],
            "delta": round(flow_display["delta"], 4),
            "cumulative_delta": round(flow_display["cumulative_delta"], 4),
            "buy_volume": round(flow_display["buy_volume"], 4),
            "sell_volume": round(flow_display["sell_volume"], 4),
            "buy_ratio": round(flow_display["buy_ratio"], 4),
        }

        walls = state.heatmap.walls() if state.heatmap else []
        whales = state.whales.snapshot() if state.whales else {"count": 0, "net_notional": 0.0, "prints": []}
        signal = self.signal_engine.evaluate(all_candles, state.book, flow_full, walls, whales, decimals)

        ticker = self.tick(symbol)
        first_close = all_candles[offset].close
        change_pct = ((all_candles[-1].close - first_close) / first_close * 100.0) if first_close else 0.0
        window = all_candles[offset:]

        payload: dict[str, Any] = {
            "type": "view",
            "symbol": symbol,
            "resolution": resolution,
            "server_time": int(time.time() * 1000),
            "feed": self.feed_name.get(symbol, "none"),
            "feed_note": self.feed_notes.get(symbol),
            "price_decimals": decimals,
            "tick_size": state.cfg.tick_size,
            "candles": [c.to_dict() for c in window],
            "ticker": {
                "price": ticker["price"],
                "bid": ticker["bid"],
                "ask": ticker["ask"],
                "spread": state.book.spread,
                "change_pct": round(change_pct, 3),
                "high": max(c.high for c in window),
                "low": min(c.low for c in window),
                "volume": round(sum(c.volume for c in window), 4),
            },
            "indicators": {"series": ind_series, "latest": ind_full["latest"]},
            "flow": flow,
            "order_book": state.book.depth(18),
            "heatmap": state.heatmap.grid(self.settings.heatmap_columns, self.settings.heatmap_levels) if state.heatmap else {},
            "whales": whales,
            "signal": signal,
            "summary": self.signal_engine.plain_summary(symbol, signal, decimals),
            "alerts": list(self.alerts)[-8:],
            "alert_rules": [dict(rule) for rule in self.alert_rules if rule["active"] and rule["symbol"] == symbol],
            "_version": state.version,
        }
        self._view_cache[(symbol, resolution)] = payload
        return payload

    def _empty_view(self, state: SymbolState, resolution: str) -> dict[str, Any]:
        ticker = self.tick(state.cfg.symbol)
        return {
            "type": "view",
            "symbol": state.cfg.symbol,
            "resolution": resolution,
            "server_time": int(time.time() * 1000),
            "feed": self.feed_name.get(state.cfg.symbol, "none"),
            "feed_note": self.feed_notes.get(state.cfg.symbol),
            "price_decimals": state.cfg.price_decimals,
            "tick_size": state.cfg.tick_size,
            "candles": [],
            "ticker": {**ticker, "spread": None, "change_pct": 0.0, "high": ticker["price"], "low": ticker["price"], "volume": 0.0},
            "indicators": {"series": {}, "latest": {}},
            "flow": {"delta_series": [], "cum_delta_series": [], "large_prints": [], "delta": 0.0, "cumulative_delta": 0.0, "buy_ratio": 0.5, "buy_volume": 0.0, "sell_volume": 0.0},
            "order_book": {"bids": [], "asks": [], "time": 0, "imbalance": 0.0, "spread": None},
            "heatmap": {"times": [], "rows": [], "walls": [], "max": 0.0},
            "whales": {"symbol": state.cfg.symbol, "threshold_notional": state.cfg.whale_notional, "count": 0, "net_notional": 0.0, "buy_notional": 0.0, "sell_notional": 0.0, "prints": []},
            "signal": SignalEngine._empty(),
            "summary": f"{state.cfg.symbol} is waiting for data.",
            "alerts": list(self.alerts)[-8:],
            "alert_rules": [],
        }

    # ------------------------------------------------------------------
    # AI + commands
    # ------------------------------------------------------------------
    def ai_summary(self, symbol: str, resolution: str) -> dict[str, Any]:
        state = self.states[symbol]
        view = self.view(symbol, resolution)

        extra = {
            "price": view["ticker"]["price"],
            "order_book": {"bid": view["ticker"]["bid"], "ask": view["ticker"]["ask"], "spread": view["ticker"]["spread"]},
            "top_whale_prints": view["whales"]["prints"][:3],
            "heatmap_walls": view["heatmap"].get("walls", [])[:3],
        }
        result = self.ai.summarize(symbol, view["signal"], state.cfg.price_decimals, extra)
        return {"type": "ai_summary", "symbol": symbol, "resolution": resolution, **result}

    async def handle_command(self, text: str, current_symbol: str, current_resolution: str = "5m") -> dict[str, Any]:
        parsed = parse_command(text)
        intent = parsed.get("intent", "unknown")
        symbol = parsed.get("symbol") or current_symbol
        if symbol not in self.states:
            symbol = next(iter(self.states))
        state = self.states[symbol]
        decimals = state.cfg.price_decimals
        resolution = parsed.get("resolution") or current_resolution
        if resolution not in RESOLUTION_MS and resolution not in self.settings.resolutions:
            resolution = current_resolution
        result: dict[str, Any] = {"type": "command_result", "intent": intent, "ok": bool(parsed.get("ok", True)), "symbol": symbol, "speak": parsed.get("speak", "")}

        def fmt(value: float) -> str:
            return f"{value:,.{decimals}f}"

        if intent == "show":
            resolution = parsed.get("resolution") or current_resolution
            result["action"] = {"symbol": symbol, "resolution": resolution}
            result["speak"] = f"Showing {symbol} on {resolution}."
        elif intent == "timeframe":
            requested = parsed.get("resolution") or resolution
            if requested not in self.settings.resolutions:
                result["ok"] = False
                result["speak"] = f"I do not have a {requested} chart. Available timeframes are {', '.join(self.settings.resolutions)}."
            else:
                result["action"] = {"resolution": requested}
                result["speak"] = f"Timeframe is now {requested}."
        elif intent == "show_panel":
            result["action"] = {"panel": parsed.get("panel", "heatmap")}
        elif intent == "set_alert":
            price = float(parsed.get("price", 0.0))
            if price <= 0:
                result["ok"] = False
                result["speak"] = "I need a price for the alert."
            else:
                rule = self.add_alert_rule(symbol, price, parsed.get("direction", "auto"))
                current = self.tick(symbol)["price"]
                result["action"] = {"alert": rule}
                result["speak"] = f"Alert set for {symbol} {rule['direction']} {price:g}. The price is now {fmt(current)}."
        elif intent == "read_price":
            tick = self.tick(symbol)
            result["speak"] = f"{symbol} is {fmt(tick['price'])}. Bid {fmt(tick['bid'])}, ask {fmt(tick['ask'])}."
            result["text"] = result["speak"]
        elif intent == "bias":
            view = self.view(symbol, resolution)
            result["speak"] = SignalEngine.plain_summary(symbol, view["signal"], decimals)
            result["text"] = result["speak"]
            result["action"] = {"symbol": symbol, "resolution": resolution}
        elif intent == "ai_summary":
            ai_result = self.ai_summary(symbol, resolution)
            result["text"] = ai_result["text"]
            result["speak"] = ai_result["text"]
            result["source"] = ai_result["source"]
            result["action"] = {"symbol": symbol, "resolution": resolution}
        elif intent == "read_whales":
            snap = state.whales.snapshot(5) if state.whales else {"count": 0, "net_notional": 0}
            if snap["count"] == 0:
                result["speak"] = f"No whale prints on {symbol} yet. A print counts above ${state.cfg.whale_notional:,.0f}."
            else:
                direction = "net buying" if snap["net_notional"] >= 0 else "net selling"
                latest = snap["prints"][0] if snap["prints"] else None
                tail = f" The latest was a {latest['side']} of ${latest['notional']:,.0f} at {fmt(latest['price'])}." if latest else ""
                result["speak"] = f"{symbol} has {snap['count']} whale prints. Net flow is {direction} ${abs(snap['net_notional']):,.0f}.{tail}"
            result["text"] = result["speak"]
        elif intent == "read_heatmap":
            walls = state.heatmap.walls() if state.heatmap else []
            bid_walls = [w for w in walls if w["side"] == "bid"]
            ask_walls = [w for w in walls if w["side"] == "ask"]
            parts = []
            if bid_walls:
                w = bid_walls[0]
                parts.append(f"Largest bid wall at {fmt(w['price'])} with {w['size']:.2f} units (${w['notional']:,.0f}).")
            if ask_walls:
                w = ask_walls[0]
                parts.append(f"Largest ask wall at {fmt(w['price'])} with {w['size']:.2f} units (${w['notional']:,.0f}).")
            result["speak"] = " ".join(parts) if parts else f"No large liquidity walls near the price on {symbol}."
            result["text"] = result["speak"]
        elif intent == "read_book":
            book = state.book
            imb = book.imbalance()
            lean = "bid-heavy" if imb > 0.1 else "ask-heavy" if imb < -0.1 else "balanced"
            spread = fmt(book.spread) if book.spread is not None else "unknown"
            result["speak"] = f"{symbol} order book is {lean}, imbalance {imb:+.2f}. Spread is {spread}."
            result["text"] = result["speak"]
        elif intent == "read_flow":
            flow = order_flow(list(state.trades), RESOLUTION_MS.get(resolution, RESOLUTION_MS["5m"]))
            side = "buyers" if flow["buy_ratio"] >= 0.5 else "sellers"
            result["speak"] = f"Buy ratio is {flow['buy_ratio'] * 100:.0f} percent, so {side} are more active. Latest delta is {flow['delta']:+.2f} units."
            result["text"] = result["speak"]
        elif intent == "mute":
            result["action"] = {"mute": True}
        elif intent == "help":
            result["speak"] = parsed["speak"]
        else:
            result["speak"] = parsed.get("speak") or "I did not understand that."
        return result