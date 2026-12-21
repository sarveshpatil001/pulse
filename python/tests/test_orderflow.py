from pulse.models import Trade
from pulse.orderflow import classify, large_prints, order_flow


def make_trades():
    return [
        Trade(1_000, 100.0, 1.0, "buy"),
        Trade(2_000, 100.5, 2.0, "sell"),
        Trade(61_000, 101.0, 3.0, "buy"),
        Trade(62_000, 101.5, 1.0, "buy"),
        Trade(63_000, 101.2, 5.0, "sell"),
    ]


def test_order_flow_delta_per_bucket():
    flow = order_flow(make_trades(), bucket_ms=60_000)
    assert len(flow["delta_series"]) == 2
    first, second = flow["delta_series"]
    assert first["delta"] == -1.0  # 1 buy - 2 sell
    assert second["delta"] == -1.0  # 4 buy - 5 sell
    assert flow["cumulative_delta"] == -2.0
    assert flow["buy_volume"] == 5.0
    assert flow["sell_volume"] == 7.0
    assert flow["buy_ratio"] == 5.0 / 12.0
    assert flow["cum_delta_series"][-1]["value"] == -2.0


def test_large_prints():
    prints = large_prints(make_trades(), threshold_notional=300.0)
    assert [p["notional"] for p in prints] == [506.0, 303.0]
    assert prints[0]["side"] == "sell"


def test_order_flow_uses_large_prints():
    flow = order_flow(make_trades(), bucket_ms=60_000, large_threshold=300.0)
    assert len(flow["large_prints"]) == 2


def test_classify_tick_rule():
    trades = [Trade(1, 100, 1, ""), Trade(2, 101, 1, ""), Trade(3, 100, 1, "")]
    clean = classify(trades)
    assert [t.side for t in clean] == ["buy", "buy", "sell"]


def test_empty_flow():
    flow = order_flow([], bucket_ms=60_000)
    assert flow["delta"] == 0.0 and flow["buy_ratio"] == 0.5 and flow["large_prints"] == []
