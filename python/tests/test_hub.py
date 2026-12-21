import asyncio
from dataclasses import replace

import pytest

from pulse.config import Settings
from pulse.feeds.demo import DemoFeed
from pulse.hub import MarketHub
from pulse.models import Trade


def make_settings(**overrides):
    base = Settings.from_env()
    symbols = {
        "BTCUSD": replace(base.symbols["BTCUSD"], feed="demo"),
        "XAUUSD": replace(base.symbols["XAUUSD"], feed="demo"),
    }
    return replace(base, symbols=symbols, demo_speed=5.0, llm_api_key="", broadcast_ms=200, tick_ms=50, **overrides)


def run(coro):
    return asyncio.run(coro)


def test_demo_feed_history_and_events():
    async def scenario():
        settings = make_settings()
        feed = DemoFeed(list(settings.symbols.values()), speed=5.0)
        history = await feed.history("BTCUSD", "5m", 120)
        assert len(history) == 120
        assert all(c.high >= max(c.open, c.close) and c.low <= min(c.open, c.close) for c in history)
        events = []

        async def emit(evt):
            events.append(evt)

        task = asyncio.create_task(feed.run(emit))
        await asyncio.sleep(0.6)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        trades = [e for e in events if e["type"] == "trade"]
        books = [e for e in events if e["type"] == "book"]
        assert len(trades) > 5 and len(books) >= 2
        for book in books:
            bids = book["bids"]
            asks = book["asks"]
            assert bids[0][0] < asks[0][0]
            assert all(bids[i][0] >= bids[i + 1][0] for i in range(len(bids) - 1))
            assert all(asks[i][0] <= asks[i + 1][0] for i in range(len(asks) - 1))

    run(scenario())


def test_hub_builds_view_and_alerts():
    async def scenario():
        settings = make_settings()
        hub = MarketHub(settings)
        state = hub.states["BTCUSD"]
        base = 64_000_000  # ms, aligned to 1m
        for i in range(80):
            t = base + i * 20_000
            hub._on_book(state, {"time": t, "bids": [[64000 - k * 0.5, 0.5 + k * 0.1] for k in range(20)], "asks": [[64000 + 0.5 + k * 0.5, 0.2 + k * 0.05] for k in range(20)]})
            await hub._on_trade(state, Trade(t, 64000 + (i % 5) * 0.5, 0.5 if i % 10 else 5.0, "buy" if i % 3 else "sell"))
        view = hub.view("BTCUSD", "5m")
        assert view["symbol"] == "BTCUSD" and len(view["candles"]) > 0
        assert view["ticker"]["price"] > 0
        assert view["order_book"]["bids"] and view["order_book"]["asks"]
        assert view["whales"]["count"] >= 1
        assert view["heatmap"]["rows"]
        assert "signal" in view and view["signal"]["bias"] in ("bullish", "bearish", "neutral")
        assert view["flow"]["delta_series"]
        assert view["summary"].startswith("BTCUSD bias")
        assert view["order_book"]["imbalance"] != 0

        price = view["ticker"]["price"]
        rule = hub.add_alert_rule("BTCUSD", price + 10, "above")
        assert rule["active"] is True and rule["direction"] == "above"
        fired = hub._check_price_alerts(state, price + 11)
        assert len(fired) == 1 and fired[0]["kind"] == "price"
        assert rule["active"] is False
        assert hub._check_price_alerts(state, price + 12) == []

    run(scenario())


def test_hub_commands():
    async def scenario():
        settings = make_settings()
        hub = MarketHub(settings)
        state = hub.states["XAUUSD"]
        for i in range(60):
            await hub._on_trade(state, Trade(1_700_000_000_000 + i * 5_000, 2350 + (i % 7) * 0.1, 2.0 if i % 9 else 100.0, "buy" if i % 2 else "sell"))
        hub._on_book(state, {"time": 1_700_000_300_000, "bids": [[2350 + k * 0.1, 2.0 + (40.0 if k == 3 else k * 0.1)] for k in range(15)][::-1], "asks": [[2351 + k * 0.1, 2.0 + (30.0 if k == 3 else k * 0.1)] for k in range(15)]})

        res = await hub.handle_command("show bitcoin", "XAUUSD", "5m")
        assert res["action"] == {"symbol": "BTCUSD", "resolution": "5m"}
        res = await hub.handle_command("switch to 15 minutes", "XAUUSD", "5m")
        assert res["action"] == {"resolution": "15m"}
        res = await hub.handle_command("switch to 7 minutes", "XAUUSD", "5m")
        assert res["ok"] is False and "Available timeframes" in res["speak"]
        res = await hub.handle_command("set alert at 2400 above", "XAUUSD", "5m")
        assert res["ok"] and res["action"]["alert"]["symbol"] == "XAUUSD" and res["action"]["alert"]["price"] == 2400.0
        res = await hub.handle_command("read the price", "XAUUSD", "5m")
        assert "XAUUSD is" in res["speak"]
        res = await hub.handle_command("what is the bias", "XAUUSD", "5m")
        assert "bias is" in res["speak"]
        res = await hub.handle_command("read whales", "XAUUSD", "5m")
        assert "whale prints" in res["speak"]
        res = await hub.handle_command("read the heatmap", "XAUUSD", "5m")
        assert "wall" in res["speak"].lower()
        res = await hub.handle_command("analyze gold", "XAUUSD", "5m")
        assert res["source"] == "template" and "XAUUSD" in res["text"]
        res = await hub.handle_command("read order book", "XAUUSD", "5m")
        assert "imbalance" in res["speak"]

    run(scenario())


def test_ai_template_only_uses_engine_data():
    async def scenario():
        settings = make_settings()
        hub = MarketHub(settings)
        state = hub.states["BTCUSD"]
        for i in range(70):
            await hub._on_trade(state, Trade(1_700_000_000_000 + i * 10_000, 64000 + i, 0.1, "buy"))
        out = hub.ai_summary("BTCUSD", "5m")
        assert out["source"] == "template"
        assert "not financial advice" in out["text"]
        assert "BTCUSD" in out["text"]
