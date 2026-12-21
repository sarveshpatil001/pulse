"""Technical indicators as pure functions over plain lists."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from .models import Candle

Series = list[Optional[float]]


def sma(values: Sequence[float], period: int) -> Series:
    out: Series = [None] * len(values)
    if period <= 0:
        return out
    running = 0.0
    for i, value in enumerate(values):
        running += value
        if i >= period:
            running -= values[i - period]
        if i >= period - 1:
            out[i] = running / period
    return out


def ema(values: Sequence[float], period: int) -> Series:
    out: Series = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2.0 / (period + 1)
    prev = sum(values[:period]) / period
    out[period - 1] = prev
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def _ema_of_series(series: Series, period: int) -> Series:
    out: Series = [None] * len(series)
    seed: list[float] = []
    prev: Optional[float] = None
    k = 2.0 / (period + 1)
    for i, value in enumerate(series):
        if value is None:
            continue
        if prev is None:
            seed.append(value)
            if len(seed) == period:
                prev = sum(seed) / period
                out[i] = prev
        else:
            prev = value * k + prev * (1 - k)
            out[i] = prev
    return out


def rsi(closes: Sequence[float], period: int = 14) -> Series:
    out: Series = [None] * len(closes)
    if period <= 0 or len(closes) <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        change = closes[i] - closes[i - 1]
        gains += max(change, 0.0)
        losses += max(-change, 0.0)
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = _rsi_value(avg_gain, avg_loss)
    for i in range(period + 1, len(closes)):
        change = closes[i] - closes[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0.0)) / period
        out[i] = _rsi_value(avg_gain, avg_loss)
    return out


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def macd(closes: Sequence[float], fast: int = 12, slow: int = 26, signal_period: int = 9) -> dict[str, Series]:
    fast_line = ema(closes, fast)
    slow_line = ema(closes, slow)
    line: Series = [
        (f - s) if (f is not None and s is not None) else None
        for f, s in zip(fast_line, slow_line)
    ]
    signal_line = _ema_of_series(line, signal_period)
    histogram: Series = [
        (m - s) if (m is not None and s is not None) else None
        for m, s in zip(line, signal_line)
    ]
    return {"macd": line, "signal": signal_line, "histogram": histogram}


def bollinger(closes: Sequence[float], period: int = 20, mult: float = 2.0) -> dict[str, Series]:
    middle = sma(closes, period)
    upper: Series = [None] * len(closes)
    lower: Series = [None] * len(closes)
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1 : i + 1]
        mean = middle[i] or 0.0
        variance = sum((v - mean) ** 2 for v in window) / period
        deviation = variance ** 0.5
        upper[i] = mean + mult * deviation
        lower[i] = mean - mult * deviation
    return {"middle": middle, "upper": upper, "lower": lower}


def atr(candles: Sequence[Candle], period: int = 14) -> Series:
    out: Series = [None] * len(candles)
    if period <= 0 or len(candles) <= period:
        return out
    trs: list[float] = [candles[0].high - candles[0].low]
    for i in range(1, len(candles)):
        current = candles[i]
        prev_close = candles[i - 1].close
        trs.append(
            max(
                current.high - current.low,
                abs(current.high - prev_close),
                abs(current.low - prev_close),
            )
        )
    prev = sum(trs[1 : period + 1]) / period
    out[period] = prev
    for i in range(period + 1, len(candles)):
        prev = (prev * (period - 1) + trs[i]) / period
        out[i] = prev
    return out


def stochastic(
    candles: Sequence[Candle], k_period: int = 14, d_period: int = 3, smooth: int = 3
) -> dict[str, Series]:
    n = len(candles)
    raw_k: Series = [None] * n
    for i in range(k_period - 1, n):
        window = candles[i - k_period + 1 : i + 1]
        highest = max(c.high for c in window)
        lowest = min(c.low for c in window)
        span = highest - lowest
        raw_k[i] = 50.0 if span == 0 else (candles[i].close - lowest) / span * 100.0
    k_line = _smooth_series(raw_k, smooth)
    d_line = _smooth_series(k_line, d_period)
    return {"k": k_line, "d": d_line}


def _smooth_series(series: Series, period: int) -> Series:
    if period <= 1:
        return list(series)
    out: Series = [None] * len(series)
    window: list[float] = []
    for i, value in enumerate(series):
        if value is None:
            window.clear()
            continue
        window.append(value)
        if len(window) > period:
            window.pop(0)
        if len(window) == period:
            out[i] = sum(window) / period
    return out


def vwap(candles: Sequence[Candle]) -> Series:
    out: Series = [None] * len(candles)
    pv = 0.0
    vol = 0.0
    for i, c in enumerate(candles):
        typical = (c.high + c.low + c.close) / 3.0
        v = c.volume if c.volume > 0 else 1e-9
        pv += typical * v
        vol += v
        out[i] = pv / vol if vol > 0 else None
    return out


def last_value(series: Series) -> Optional[float]:
    for value in reversed(series):
        if value is not None:
            return value
    return None


def compute(candles: Sequence[Candle]) -> dict[str, Any]:
    closes = [c.close for c in candles]
    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)
    ema200 = ema(closes, 200)
    rsi14 = rsi(closes, 14)
    macd_data = macd(closes)
    bb = bollinger(closes, 20, 2.0)
    atr14 = atr(candles, 14)
    stoch = stochastic(candles, 14, 3, 3)
    vwap_line = vwap(candles)

    latest = {
        "close": closes[-1] if closes else None,
        "ema20": last_value(ema20),
        "ema50": last_value(ema50),
        "ema200": last_value(ema200),
        "rsi": last_value(rsi14),
        "macd": last_value(macd_data["macd"]),
        "macd_signal": last_value(macd_data["signal"]),
        "macd_hist": last_value(macd_data["histogram"]),
        "bb_middle": last_value(bb["middle"]),
        "bb_upper": last_value(bb["upper"]),
        "bb_lower": last_value(bb["lower"]),
        "atr": last_value(atr14),
        "stoch_k": last_value(stoch["k"]),
        "stoch_d": last_value(stoch["d"]),
        "vwap": last_value(vwap_line),
    }
    series = {
        "ema20": ema20,
        "ema50": ema50,
        "ema200": ema200,
        "rsi": rsi14,
        "macd": macd_data["macd"],
        "macd_signal": macd_data["signal"],
        "macd_hist": macd_data["histogram"],
        "bb_middle": bb["middle"],
        "bb_upper": bb["upper"],
        "bb_lower": bb["lower"],
        "vwap": vwap_line,
        "stoch_k": stoch["k"],
        "stoch_d": stoch["d"],
    }
    return {"latest": latest, "series": series}


def round_series(series: Sequence[Optional[float]], digits: int = 4) -> list[Optional[float]]:
    return [None if v is None else round(v, digits) for v in series]
