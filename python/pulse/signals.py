"""Rule-based market bias engine."""

from __future__ import annotations

from typing import Any, Optional

from . import indicators
from .models import Candle, OrderBook


class SignalEngine:
    def evaluate(
        self,
        candles: list[Candle],
        book: Optional[OrderBook],
        flow: dict[str, Any],
        walls: list[dict[str, Any]],
        whales: dict[str, Any],
        price_decimals: int = 2,
    ) -> dict[str, Any]:
        if not candles:
            return self._empty()

        ind = indicators.compute(candles)["latest"]
        close = candles[-1].close
        score = 0.0
        reasons: list[dict[str, Any]] = []

        def add(factor: str, points: float, note: str) -> None:
            nonlocal score
            if points == 0:
                return
            score += points
            reasons.append({"factor": factor, "points": round(points, 1), "note": note})

        def fmt(value: float) -> str:
            return f"{value:,.{price_decimals}f}"

        ema20, ema50 = ind.get("ema20"), ind.get("ema50")
        if ema20 is not None and ema50 is not None:
            if close > ema20 > ema50:
                add("trend", 20, f"Price {fmt(close)} is above EMA20 and EMA50. Trend is up.")
            elif close < ema20 < ema50:
                add("trend", -20, f"Price {fmt(close)} is below EMA20 and EMA50. Trend is down.")
            elif close > ema50:
                add("trend", 8, f"Price is above EMA50 ({fmt(ema50)}) but EMA20 has not confirmed.")
            else:
                add("trend", -8, f"Price is below EMA50 ({fmt(ema50)}) but EMA20 has not confirmed.")

        rsi_value = ind.get("rsi")
        if rsi_value is not None:
            if rsi_value >= 70:
                add("rsi", -8, f"RSI is {rsi_value:.1f}. The market is overbought. Watch for a pullback.")
            elif rsi_value <= 30:
                add("rsi", 8, f"RSI is {rsi_value:.1f}. The market is oversold. Watch for a bounce.")
            elif rsi_value > 55:
                add("rsi", 8, f"RSI is {rsi_value:.1f}. Momentum leans up.")
            elif rsi_value < 45:
                add("rsi", -8, f"RSI is {rsi_value:.1f}. Momentum leans down.")

        hist = ind.get("macd_hist")
        if hist is not None:
            if hist > 0:
                add("macd", 12, "MACD histogram is positive. Short-term momentum is up.")
            elif hist < 0:
                add("macd", -12, "MACD histogram is negative. Short-term momentum is down.")

        vwap_value = ind.get("vwap")
        if vwap_value is not None:
            if close > vwap_value:
                add("vwap", 8, f"Price is above VWAP ({fmt(vwap_value)}). Buyers control the session so far.")
            elif close < vwap_value:
                add("vwap", -8, f"Price is below VWAP ({fmt(vwap_value)}). Sellers control the session so far.")

        imbalance = book.imbalance() if book else 0.0
        if imbalance > 0.15:
            add("order_book", 15, f"Order book is bid-heavy (imbalance +{imbalance:.2f}). Bids outweigh asks near price.")
        elif imbalance < -0.15:
            add("order_book", -15, f"Order book is ask-heavy (imbalance {imbalance:.2f}). Asks outweigh bids near price.")

        delta = float(flow.get("delta") or 0.0)
        cum_delta = float(flow.get("cumulative_delta") or 0.0)
        buy_ratio = float(flow.get("buy_ratio") or 0.5)
        if delta > 0:
            add("order_flow", 10, f"Latest candle delta is positive (+{delta:.2f}). Buyers hit the ask more.")
        elif delta < 0:
            add("order_flow", -10, f"Latest candle delta is negative ({delta:.2f}). Sellers hit the bid more.")
        if buy_ratio >= 0.58:
            add("order_flow_bias", 6, f"{buy_ratio * 100:.0f}% of recent volume was buying.")
        elif buy_ratio <= 0.42:
            add("order_flow_bias", -6, f"{(1 - buy_ratio) * 100:.0f}% of recent volume was selling.")

        key_levels: list[dict[str, Any]] = []
        for wall in walls[:4]:
            key_levels.append(
                {
                    "price": wall["price"],
                    "side": "support" if wall["side"] == "bid" else "resistance",
                    "size": wall["size"],
                    "notional": wall["notional"],
                }
            )
        bid_walls = [w for w in walls if w["side"] == "bid" and w["price"] <= close]
        ask_walls = [w for w in walls if w["side"] == "ask" and w["price"] >= close]
        if bid_walls:
            wall = max(bid_walls, key=lambda w: w["size"])
            add("liquidity", 10, f"Large bid wall at {fmt(wall['price'])} ({wall['size']:.2f} units). It can act as support.")
        if ask_walls:
            wall = max(ask_walls, key=lambda w: w["size"])
            add("liquidity", -10, f"Large ask wall at {fmt(wall['price'])} ({wall['size']:.2f} units). It can act as resistance.")

        net = float(whales.get("net_notional") or 0.0)
        count = int(whales.get("count") or 0)
        if count > 0:
            if net > 0:
                add("whales", 12, f"Whale prints are net buying: +${net:,.0f} across {count} large trades.")
            elif net < 0:
                add("whales", -12, f"Whale prints are net selling: -${abs(net):,.0f} across {count} large trades.")
        else:
            add("whales", 0, "No whale-size prints on the tape yet.")

        score = max(-100.0, min(100.0, score))
        if score >= 20:
            bias = "bullish"
        elif score <= -20:
            bias = "bearish"
        else:
            bias = "neutral"
        confidence = min(100.0, abs(score))
        reasons.sort(key=lambda r: abs(r["points"]), reverse=True)
        return {
            "score": round(score, 1),
            "bias": bias,
            "confidence": round(confidence, 1),
            "reasons": reasons,
            "key_levels": key_levels,
            "indicators": {
                "ema20": ind.get("ema20"),
                "ema50": ind.get("ema50"),
                "ema200": ind.get("ema200"),
                "rsi": ind.get("rsi"),
                "macd_hist": ind.get("macd_hist"),
                "vwap": ind.get("vwap"),
                "atr": ind.get("atr"),
                "stoch_k": ind.get("stoch_k"),
                "stoch_d": ind.get("stoch_d"),
                "bb_upper": ind.get("bb_upper"),
                "bb_lower": ind.get("bb_lower"),
            },
            "order_book_imbalance": round(imbalance, 4),
            "order_flow_delta": delta,
            "cumulative_delta": cum_delta,
            "buy_ratio": buy_ratio,
            "whale_net_notional": net,
        }

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {
            "score": 0.0,
            "bias": "neutral",
            "confidence": 0.0,
            "reasons": [],
            "key_levels": [],
            "indicators": {},
            "order_book_imbalance": 0.0,
            "order_flow_delta": 0.0,
            "cumulative_delta": 0.0,
            "buy_ratio": 0.5,
            "whale_net_notional": 0.0,
        }

    @staticmethod
    def plain_summary(symbol: str, signal: dict[str, Any], price_decimals: int = 2) -> str:
        bias = signal.get("bias", "neutral")
        score = signal.get("score", 0.0)
        head = f"{symbol} bias is {bias} with a score of {score:+.0f} out of 100."
        top = [r["note"] for r in signal.get("reasons", [])[:3]]
        return " ".join([head] + top)
