import time
from dataclasses import replace

from fastapi.testclient import TestClient

from pulse.config import Settings
from pulse.server import create_app


def make_settings():
    base = Settings.from_env()
    symbols = {name: replace(cfg, feed="demo") for name, cfg in base.symbols.items()}
    return replace(base, symbols=symbols, demo_speed=6.0, broadcast_ms=250, tick_ms=60, llm_api_key="")


def test_rest_and_websocket():
    app = create_app(make_settings())
    with TestClient(app) as client:
        # let the demo feed produce data
        time.sleep(1.5)
        health = client.get("/api/health").json()
        assert health["ok"] is True
        assert health["feeds"] == {"BTCUSD": "demo", "XAUUSD": "demo"}

        meta = client.get("/api/meta").json()
        assert [s["symbol"] for s in meta["symbols"]] == ["BTCUSD", "XAUUSD"]
        assert "5m" in meta["resolutions"]

        snap = client.get("/api/snapshot", params={"symbol": "BTCUSD", "resolution": "1m"}).json()
        assert snap["type"] == "view" and snap["symbol"] == "BTCUSD"
        assert len(snap["candles"]) > 10
        assert snap["order_book"]["bids"]
        assert "signal" in snap and "heatmap" in snap

        assert client.get("/api/snapshot", params={"symbol": "DOGEUSD"}).status_code == 404

        cmd = client.post("/api/command", json={"text": "show gold", "symbol": "BTCUSD"}).json()
        assert cmd["action"]["symbol"] == "XAUUSD"

        alert = client.post("/api/alerts", json={"symbol": "XAUUSD", "price": 9999, "direction": "above"})
        assert alert.status_code == 200 and alert.json()["symbol"] == "XAUUSD"
        rule_id = alert.json()["id"]
        assert client.delete(f"/api/alerts/{rule_id}").json()["ok"] is True

        ai = client.post("/api/ai/summary", params={"symbol": "XAUUSD"}).json()
        assert ai["source"] == "template" and "XAUUSD" in ai["text"]

        assert client.post("/api/voice/speak", json={"text": "hello"}).status_code == 501

        page = client.get("/")
        assert page.status_code == 200 and "Pulse" in page.text

        with client.websocket_connect("/ws") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello" and "BTCUSD" in hello["symbols"]
            view = ws.receive_json()
            assert view["type"] == "view"
            ws.send_json({"type": "subscribe", "symbol": "XAUUSD", "resolution": "5m"})
            messages = []
            deadline = time.time() + 4
            while time.time() < deadline and len(messages) < 6:
                msg = ws.receive_json()
                messages.append(msg)
            assert any(m["type"] == "view" and m["symbol"] == "XAUUSD" for m in messages)
            assert any(m["type"] == "tick" and m["symbol"] == "XAUUSD" for m in messages)
            ws.send_json({"type": "command", "text": "what is the bias"})
            reply = None
            for _ in range(10):
                msg = ws.receive_json()
                if msg["type"] == "command_result":
                    reply = msg
                    break
            assert reply is not None and "bias is" in reply["speak"]
