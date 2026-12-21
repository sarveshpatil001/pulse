"""Offline tests for the Delta Exchange payload parsing (shapes captured from the live socket)."""

from dataclasses import replace

from pulse.config import Settings
from pulse.feeds.delta import DeltaFeed


def make_feed():
    base = Settings.from_env()
    btc = replace(base.symbols["BTCUSD"], feed="delta", contract_value=0.001)
    return DeltaFeed([btc], base)


def test_trade_parsing_and_contract_scaling():
    feed = make_feed()
    msg = {"p": "45573.0", "r": "m", "s": 3.0, "sy": "BTCUSD", "t": 1797825358987032, "ts": 1797825359005206, "type": "trades"}
    events = feed._parse(msg)
    assert len(events) == 1
    trade = events[0]["trade"]
    assert trade.price == 45573.0
    assert trade.size == 0.003  # 3 contracts x 0.001 BTC
    assert trade.time == 1797825358987  # microseconds -> milliseconds
    assert trade.side == "buy"
    # next trade at a lower price is a sell by the tick rule
    lower = dict(msg, p="45570.0", t=1797825359999999)
    assert feed._parse(lower)[0]["trade"].side == "sell"


def test_book_snapshot_update_and_removal():
    feed = make_feed()
    snap = {"type": "ob_updates", "action": "snapshot", "sy": "BTCUSD", "ts": 1797825339179011,
            "b": [["45547.5", "1000"], ["45547.0", "2000"]], "a": [["45548.0", "3000"]]}
    book = feed._parse(snap)[0]
    assert book["bids"][0] == (45547.5, 1.0) and book["asks"][0] == (45548.0, 3.0)
    update = {"type": "ob_updates", "action": "update", "sy": "BTCUSD", "ts": 1797825339282261,
              "b": [["45547.5", "0"], ["45546.5", "500"]], "a": [["45548.0", "4000"]]}
    book = feed._parse(update)[0]
    bid_prices = [p for p, _ in book["bids"]]
    assert 45547.5 not in bid_prices and 45546.5 in bid_prices
    assert book["asks"][0] == (45548.0, 4.0)


def test_unknown_symbol_and_messages_ignored():
    feed = make_feed()
    assert feed._parse({"type": "trades", "sy": "ETHUSD", "p": "3000", "s": 1, "t": 1}) == []
    assert feed._parse({"type": "subscriptions", "channels": []}) == []
    assert feed._parse({"type": "ob_updates", "sy": "BTCUSD", "action": "snapshot", "b": [], "a": []}) == []
    assert feed._to_ms(1797825339) == 1797825339000
    assert feed._to_ms(1797825339179011) == 1797825339179
    assert feed._to_ms(1797825339179) == 1797825339179
