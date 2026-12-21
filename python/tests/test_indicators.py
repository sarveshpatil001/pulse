import pytest

from pulse import indicators
from pulse.models import Candle


def candles_from_closes(closes):
    out = []
    for i, c in enumerate(closes):
        out.append(Candle(i * 60_000, c - 1, c + 1.5, c - 1.5, c, 10 + i))
    return out


def test_sma_and_ema_basic():
    values = [1, 2, 3, 4, 5]
    assert indicators.sma(values, 3) == [None, None, 2.0, 3.0, 4.0]
    ema = indicators.ema(values, 3)
    assert ema[0] is None and ema[1] is None
    assert ema[2] == pytest.approx(2.0)
    assert ema[3] == pytest.approx(3.0)
    assert ema[4] == pytest.approx(4.0)


def test_rsi_bounds_and_direction():
    up = list(range(1, 40))
    rsi_up = indicators.rsi([float(v) for v in up], 14)
    assert rsi_up[-1] == pytest.approx(100.0)
    down = list(range(40, 1, -1))
    rsi_down = indicators.rsi([float(v) for v in down], 14)
    assert rsi_down[-1] == pytest.approx(0.0)
    mixed = indicators.rsi([float(v) for v in [10, 11, 10, 12, 11, 13, 12, 14, 13, 15, 14, 16, 15, 17, 16, 18]], 14)
    assert 0 <= mixed[-1] <= 100


def test_rsi_known_value():
    # Standard Wilder example closes produce ~70.5 on the first value
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
    value = indicators.rsi(closes, 14)[-1]
    assert value == pytest.approx(70.46, abs=0.1)


def test_macd_and_bollinger_shapes():
    closes = [100 + i * 0.5 for i in range(60)]
    m = indicators.macd(closes)
    assert len(m["macd"]) == 60 and len(m["signal"]) == 60 and len(m["histogram"]) == 60
    assert m["histogram"][-1] is not None
    bb = indicators.bollinger(closes, 20)
    assert bb["upper"][-1] > bb["middle"][-1] > bb["lower"][-1]


def test_atr_stoch_vwap():
    candles = candles_from_closes([100, 102, 101, 104, 103, 106, 105, 108, 107, 110] * 3)
    atr = indicators.atr(candles, 14)
    assert atr[13] is None and atr[14] is not None and atr[-1] > 0
    stoch = indicators.stochastic(candles, 14, 3, 3)
    assert 0 <= stoch["k"][-1] <= 100
    vwap = indicators.vwap(candles)
    assert vwap[0] is not None and vwap[-1] > 0


def test_compute_latest():
    candles = candles_from_closes([100 + (i % 7) * 0.3 + i * 0.05 for i in range(220)])
    result = indicators.compute(candles)
    latest = result["latest"]
    for key in ("ema20", "ema50", "ema200", "rsi", "macd", "bb_upper", "atr", "stoch_k", "vwap"):
        assert latest[key] is not None, key
    assert len(result["series"]["ema20"]) == 220
