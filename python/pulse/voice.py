"""Voice control: command parsing, plus optional speech-to-text and text-to-speech."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

from .config import normalize_resolution

SYMBOL_PATTERNS: list[tuple[str, str]] = [
    ("BTCUSD", r"\b(btc(?:usd)?|bitcoin|xbt)\b"),
    ("XAUUSD", r"\b(xau(?:usd)?|gold|bullion)\b"),
]

RESOLUTION_WORDS: list[tuple[str, str]] = [
    (r"\b(?:one|1)\s*(?:min(?:ute)?s?|m)\b", "1m"),
    (r"\b(?:three|3)\s*(?:min(?:ute)?s?|m)\b", "3m"),
    (r"\b(?:five|5)\s*(?:min(?:ute)?s?|m)\b", "5m"),
    (r"\b(?:fifteen|15)\s*(?:min(?:ute)?s?|m)\b", "15m"),
    (r"\b(?:thirty|30)\s*(?:min(?:ute)?s?|m)\b", "30m"),
    (r"\b(?:one|1)\s*(?:hour|hr|h)\b", "1h"),
    (r"\b(?:two|2)\s*(?:hours?|hrs?|h)\b", "2h"),
    (r"\b(?:four|4)\s*(?:hours?|hrs?|h)\b", "4h"),
    (r"\b(?:one|1)?\s*(?:day|daily|d)\b", "1d"),
]

NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}


def _clean(text: str) -> str:
    lowered = text.lower().strip()
    lowered = lowered.replace(",", "")
    for word, digit in NUMBER_WORDS.items():
        lowered = re.sub(rf"\b{word}\b", digit, lowered)
    return re.sub(r"\s+", " ", lowered)


def _find_symbol(text: str) -> Optional[str]:
    for symbol, pattern in SYMBOL_PATTERNS:
        if re.search(pattern, text):
            return symbol
    return None


def _find_resolution(text: str) -> Optional[str]:
    generic = re.search(
        r"\b(\d{1,3})\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\b", text
    )
    if generic:
        return f"{int(generic.group(1))}{generic.group(2)[0]}"
    direct = re.search(r"\b(\d{1,2}\s*(?:m|min|minute|minutes|h|hour|hours|d|day|daily)|m\d{1,2}|h\d|d1)\b", text)
    if direct:
        token = direct.group(1).replace(" ", "")
        token = token.replace("minute", "min").replace("minutes", "min").replace("hour", "h").replace("hours", "h")
        res = normalize_resolution(token) or normalize_resolution(token.replace("min", "m"))
        if res:
            return res
    for pattern, res in RESOLUTION_WORDS:
        if re.search(pattern, text):
            return res
    return None


def parse_command(raw: str) -> dict[str, Any]:
    text = _clean(raw or "")
    symbol = _find_symbol(text)
    resolution = _find_resolution(text)

    if not text:
        return {"intent": "unknown", "speak": "I did not hear a command.", "ok": False}

    if re.search(r"\b(analy[sz]e|analysis|bias|outlook|what do you think|opinion|signal|view|summary|summarize)\b", text):
        intent = "ai_summary" if re.search(r"\b(summary|summarize|analy[sz]e|analysis)\b", text) else "bias"
        reply = "Let me check the engine for {symbol}.".format(symbol=symbol or "the current market")
        return {"intent": intent, "symbol": symbol, "resolution": resolution, "speak": reply, "ok": True}

    if re.search(r"\b(help|what can you do|commands)\b", text):
        return {
            "intent": "help",
            "speak": "You can say: show bitcoin, show gold, switch to five minutes, set alert at 65000 above, what is the bias, read the price, read whales, or read the heatmap.",
            "ok": True,
        }

    alert = re.search(
        r"\b(?:set|add|create)?\s*(?:an?\s*)?alert\s*(?:at|for|on)?\s*(\d+(?:\.\d+)?)\s*(above|over|below|under|crosses?)?",
        text,
    )
    if alert or re.search(r"\balert\b", text):
        if alert:
            price = float(alert.group(1))
            direction = alert.group(2) or ""
            if direction in ("above", "over", "crosses", "cross", "crosses above"):
                direction = "above"
            elif direction in ("below", "under", "crosses below"):
                direction = "below"
            else:
                direction = "auto"
            if symbol is None and price > 10000:
                symbol = "BTCUSD"
            elif symbol is None and price < 5000:
                symbol = "XAUUSD"
            return {
                "intent": "set_alert",
                "symbol": symbol,
                "price": price,
                "direction": direction,
                "speak": f"Alert set for {symbol or 'the current symbol'} at {price:g}, {direction}.",
                "ok": True,
            }
        return {"intent": "unknown", "speak": "Tell me a price for the alert, for example: set alert at 65000 above.", "ok": False}

    if re.search(r"\b(show|open|switch|go|change|load|chart|view)\b", text):
        if symbol and resolution:
            return {"intent": "show", "symbol": symbol, "resolution": resolution, "speak": f"Showing {symbol} on {resolution}.", "ok": True}
        if symbol:
            return {"intent": "show", "symbol": symbol, "speak": f"Showing {symbol}.", "ok": True}
        if resolution:
            return {"intent": "timeframe", "resolution": resolution, "speak": f"Timeframe is now {resolution}.", "ok": True}
        if re.search(r"\b(heatmap|liquidity)\b", text):
            return {"intent": "show_panel", "panel": "heatmap", "speak": "Here is the liquidity heatmap.", "ok": True}
        if re.search(r"\b(order ?flow|delta|footprint)\b", text):
            return {"intent": "show_panel", "panel": "flow", "speak": "Here is the order flow panel.", "ok": True}

    if re.search(r"\b(price|quote|last|where is)\b", text):
        return {"intent": "read_price", "symbol": symbol, "speak": "Checking the price.", "ok": True}
    if re.search(r"\b(whale|whales|large prints|big trades)\b", text):
        return {"intent": "read_whales", "symbol": symbol, "speak": "Reading whale flow.", "ok": True}
    if re.search(r"\b(heatmap|liquidity)\b", text):
        return {"intent": "read_heatmap", "symbol": symbol, "speak": "Reading the heatmap.", "ok": True}
    if re.search(r"\b(order ?book|depth|book)\b", text):
        return {"intent": "read_book", "symbol": symbol, "speak": "Reading the order book.", "ok": True}
    if re.search(r"\b(order ?flow|delta|buyers?|sellers?)\b", text):
        return {"intent": "read_flow", "symbol": symbol, "speak": "Reading order flow.", "ok": True}
    if resolution:
        return {"intent": "timeframe", "resolution": resolution, "speak": f"Timeframe is now {resolution}.", "ok": True}
    if symbol:
        return {"intent": "show", "symbol": symbol, "speak": f"Showing {symbol}.", "ok": True}
    if re.search(r"\b(stop|silence|mute|quiet)\b", text):
        return {"intent": "mute", "speak": "Voice alerts are muted.", "ok": True}

    return {"intent": "unknown", "speak": "I did not understand that. Say help to hear the commands.", "ok": False}


def speech_to_text_available() -> bool:
    try:
        import faster_whisper
        return True
    except Exception:
        return False


def text_to_speech_available() -> bool:
    return shutil.which("piper") is not None


def transcribe(audio_path: str | Path, model_size: str = "base") -> str:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, _info = model.transcribe(str(audio_path), beam_size=1)
    return " ".join(segment.text.strip() for segment in segments).strip()


def speak(text: str, piper_model: str) -> bytes:
    if not text_to_speech_available():
        raise RuntimeError("Piper is not installed. Install it and set PULSE_PIPER_MODEL.")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "speech.wav"
        proc = subprocess.run(
            ["piper", "--model", piper_model, "--output_file", str(out)],
            input=text.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError(f"Piper failed: {proc.stderr.decode('utf-8', 'ignore')[:200]}")
        return out.read_bytes()
