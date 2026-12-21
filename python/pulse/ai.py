"""AI layer: turns engine numbers into a short written analysis."""

from __future__ import annotations

import json
from typing import Any, Optional

from .signals import SignalEngine

SYSTEM_PROMPT = (
    "You are a market analyst inside a trading app. You receive a JSON snapshot "
    "computed by a rules engine: price, indicators, order book pressure, order flow, "
    "liquidity walls and whale prints. Write 3 to 5 short sentences in plain English. "
    "State the bias, the two or three strongest reasons, and one level to watch. "
    "Use only numbers that appear in the JSON. Never invent prices or levels. "
    "Do not give financial advice or tell the user to buy or sell."
)


class AISummary:
    def __init__(self, api_key: str = "", base_url: str = "https://api.openai.com/v1", model: str = "gpt-4o-mini", timeout: float = 12.0) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    @property
    def llm_enabled(self) -> bool:
        return bool(self.api_key)

    def template(self, symbol: str, signal: dict[str, Any], price_decimals: int = 2) -> str:
        bias = signal.get("bias", "neutral")
        score = float(signal.get("score", 0.0))
        lines = [f"{symbol}: engine bias is {bias} ({score:+.0f}/100)."]
        for reason in signal.get("reasons", [])[:3]:
            lines.append(reason["note"])
        levels = signal.get("key_levels", [])
        if levels:
            level = levels[0]
            lines.append(
                f"Key {level['side']} level: {level['price']:,.{price_decimals}f} ({level['size']:.2f} units resting)."
            )
        lines.append("This is an automated read of live data, not financial advice.")
        return " ".join(lines)

    def _facts(self, symbol: str, signal: dict[str, Any], extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        facts = {
            "symbol": symbol,
            "bias": signal.get("bias"),
            "score": signal.get("score"),
            "confidence": signal.get("confidence"),
            "reasons": [r["note"] for r in signal.get("reasons", [])],
            "key_levels": signal.get("key_levels", []),
            "indicators": {k: (round(v, 4) if isinstance(v, (int, float)) else v) for k, v in signal.get("indicators", {}).items()},
            "order_book_imbalance": signal.get("order_book_imbalance"),
            "order_flow_delta": signal.get("order_flow_delta"),
            "cumulative_delta": signal.get("cumulative_delta"),
            "whale_net_notional": signal.get("whale_net_notional"),
        }
        if extra:
            facts.update(extra)
        return facts

    def summarize(self, symbol: str, signal: dict[str, Any], price_decimals: int = 2, extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        fallback = self.template(symbol, signal, price_decimals)
        if not self.api_key:
            return {"text": fallback, "source": "template"}
        try:
            import httpx

            payload = {
                "model": self.model,
                "temperature": 0.2,
                "max_tokens": 220,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(self._facts(symbol, signal, extra))},
                ],
            }
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"].strip()
            if not text:
                return {"text": fallback, "source": "template"}
            return {"text": text, "source": "llm"}
        except Exception as exc:
            return {"text": fallback, "source": "template", "note": f"LLM call failed: {exc}"}


def speakable(symbol: str, signal: dict[str, Any]) -> str:
    return SignalEngine.plain_summary(symbol, signal)
