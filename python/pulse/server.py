"""FastAPI + WebSocket server. Serves the dashboard and the JSON API."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import voice
from .config import RESOLUTION_MS, Settings, normalize_resolution
from .feeds import create_feeds
from .hub import MarketHub

log = logging.getLogger("pulse.server")
STATIC_DIR = Path(__file__).parent / "static"


class CommandBody(BaseModel):
    text: str
    symbol: Optional[str] = None
    resolution: Optional[str] = None


class AlertBody(BaseModel):
    symbol: str
    price: float
    direction: str = "auto"


def create_app(settings: Optional[Settings] = None, start_feeds: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        hub = MarketHub(settings)
        app.state.hub = hub
        if start_feeds:
            feeds, notes = create_feeds(settings)
            await hub.start(feeds, notes)
        yield
        await hub.stop()

    app = FastAPI(title="Pulse", version="0.1.0", lifespan=lifespan)

    def hub_of(app: FastAPI) -> MarketHub:
        return app.state.hub

    def check_symbol(hub: MarketHub, symbol: str) -> str:
        symbol = symbol.upper()
        if symbol not in hub.states:
            raise HTTPException(status_code=404, detail=f"Unknown symbol {symbol}. Use one of {list(hub.states)}.")
        return symbol

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        hub = hub_of(app)
        return {
            "ok": True,
            "feeds": hub.feed_name,
            "notes": hub.feed_notes,
            "llm": hub.ai.llm_enabled,
            "voice": {"speech_to_text": voice.speech_to_text_available(), "text_to_speech": voice.text_to_speech_available()},
        }

    @app.get("/api/meta")
    async def meta() -> dict[str, Any]:
        hub = hub_of(app)
        return {
            "symbols": [
                {
                    "symbol": symbol,
                    "feed": hub.feed_name.get(symbol, "none"),
                    "tick_size": state.cfg.tick_size,
                    "price_decimals": state.cfg.price_decimals,
                    "whale_notional": state.cfg.whale_notional,
                }
                for symbol, state in hub.states.items()
            ],
            "resolutions": list(settings.resolutions),
            "feed_notes": hub.feed_notes,
            "voice": {"speech_to_text": voice.speech_to_text_available(), "text_to_speech": voice.text_to_speech_available()},
            "llm": hub.ai.llm_enabled,
        }

    @app.get("/api/snapshot")
    async def snapshot(symbol: str = Query("BTCUSD"), resolution: str = Query("5m")) -> dict[str, Any]:
        hub = hub_of(app)
        symbol = check_symbol(hub, symbol)
        res = normalize_resolution(resolution) or resolution
        view = hub.view(symbol, res)
        return {k: v for k, v in view.items() if not k.startswith("_")}

    @app.post("/api/command")
    async def command(body: CommandBody) -> dict[str, Any]:
        hub = hub_of(app)
        symbol = body.symbol if body.symbol in hub.states else next(iter(hub.states))
        resolution = body.resolution or "5m"
        return await hub.handle_command(body.text, symbol, resolution)

    @app.post("/api/ai/summary")
    async def ai_summary(symbol: str = Query("BTCUSD"), resolution: str = Query("5m")) -> dict[str, Any]:
        hub = hub_of(app)
        symbol = check_symbol(hub, symbol)
        return hub.ai_summary(symbol, resolution)

    @app.get("/api/alerts")
    async def alerts() -> dict[str, Any]:
        hub = hub_of(app)
        return {"alerts": list(hub.alerts), "rules": hub.alert_rules}

    @app.post("/api/alerts")
    async def add_alert(body: AlertBody) -> dict[str, Any]:
        hub = hub_of(app)
        symbol = check_symbol(hub, body.symbol)
        if body.price <= 0:
            raise HTTPException(status_code=400, detail="price must be positive")
        return hub.add_alert_rule(symbol, body.price, body.direction)

    @app.delete("/api/alerts/{rule_id}")
    async def delete_alert(rule_id: int) -> dict[str, Any]:
        hub = hub_of(app)
        for rule in hub.alert_rules:
            if rule["id"] == rule_id:
                rule["active"] = False
                return {"ok": True}
        raise HTTPException(status_code=404, detail="alert not found")

    @app.post("/api/voice/transcribe")
    async def transcribe(file: UploadFile = File(...)) -> dict[str, Any]:
        if not voice.speech_to_text_available():
            raise HTTPException(status_code=501, detail="Speech-to-text is not installed. Run: pip install faster-whisper")
        suffix = Path(file.filename or "audio.webm").suffix or ".webm"
        tmp = Path("/tmp") / f"pulse_audio{suffix}"
        tmp.write_bytes(await file.read())
        try:
            text = await asyncio.to_thread(voice.transcribe, tmp)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Transcription failed: {exc}") from exc
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        return {"text": text}

    @app.post("/api/voice/speak")
    async def speak(body: CommandBody) -> Response:
        model = os.environ.get("PULSE_PIPER_MODEL", "")
        if not voice.text_to_speech_available() or not model:
            raise HTTPException(status_code=501, detail="Text-to-speech is not installed. Install Piper and set PULSE_PIPER_MODEL.")
        try:
            audio = await asyncio.to_thread(voice.speak, body.text[:600], model)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Speech failed: {exc}") from exc
        return Response(content=audio, media_type="audio/wav")

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        hub = hub_of(app)
        await ws.accept()
        client: dict[str, Any] = {
            "symbol": next(iter(hub.states)),
            "resolution": "5m" if "5m" in settings.resolutions else settings.resolutions[0],
            "queue": asyncio.Queue(maxsize=200),
        }

        async def sender() -> None:
            try:
                while True:
                    message = await client["queue"].get()
                    await ws.send_json(message)
            except (WebSocketDisconnect, RuntimeError, Exception):
                return

        async def deliver(message: dict[str, Any]) -> None:
            kind = message.get("type")
            if kind == "tick" and message.get("symbol") != client["symbol"]:
                return
            try:
                client["queue"].put_nowait(message)
            except asyncio.QueueFull:
                try:
                    client["queue"].get_nowait()
                    client["queue"].put_nowait(message)
                except Exception:
                    pass

        async def pusher() -> None:
            while True:
                await asyncio.sleep(settings.broadcast_ms / 1000.0)
                view = hub.view(client["symbol"], client["resolution"])
                payload = {k: v for k, v in view.items() if not k.startswith("_")}
                try:
                    client["queue"].put_nowait(payload)
                except asyncio.QueueFull:
                    pass

        hub.add_listener(deliver)
        sender_task = asyncio.create_task(sender())
        pusher_task = asyncio.create_task(pusher())
        try:
            await ws.send_json(
                {
                    "type": "hello",
                    "symbols": list(hub.states),
                    "resolutions": list(settings.resolutions),
                    "feed_notes": hub.feed_notes,
                    "llm": hub.ai.llm_enabled,
                    "voice": {"speech_to_text": voice.speech_to_text_available(), "text_to_speech": voice.text_to_speech_available()},
                }
            )
            await ws.send_json({k: v for k, v in hub.view(client["symbol"], client["resolution"]).items() if not k.startswith("_")})
            while True:
                message = await ws.receive_json()
                kind = message.get("type")
                if kind == "subscribe":
                    symbol = str(message.get("symbol", client["symbol"])).upper()
                    resolution = str(message.get("resolution", client["resolution"]))
                    if symbol in hub.states:
                        client["symbol"] = symbol
                    if resolution in settings.resolutions:
                        client["resolution"] = resolution
                    await ws.send_json({k: v for k, v in hub.view(client["symbol"], client["resolution"]).items() if not k.startswith("_")})
                elif kind == "command":
                    result = await hub.handle_command(str(message.get("text", "")), client["symbol"], client["resolution"])
                    action = result.get("action") or {}
                    if action.get("symbol") in hub.states:
                        client["symbol"] = action["symbol"]
                    if action.get("resolution") in settings.resolutions:
                        client["resolution"] = action["resolution"]
                    await ws.send_json(result)
                elif kind == "ai_summary":
                    result = hub.ai_summary(client["symbol"], client["resolution"])
                    await ws.send_json(result)
                elif kind == "ping":
                    await ws.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            log.debug("websocket closed: %s", exc)
        finally:
            sender_task.cancel()
            pusher_task.cancel()
            try:
                hub._listeners.remove(deliver)
            except ValueError:
                pass

    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    app = create_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
