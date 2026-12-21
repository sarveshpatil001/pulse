from pulse.voice import parse_command


def test_show_symbols_and_timeframes():
    assert parse_command("show bitcoin")["symbol"] == "BTCUSD"
    assert parse_command("show gold on the 15 minute chart")["symbol"] == "XAUUSD"
    assert parse_command("show gold on the 15 minute chart")["resolution"] == "15m"
    cmd = parse_command("switch to five minutes")
    assert cmd["intent"] == "timeframe" and cmd["resolution"] == "5m"
    cmd = parse_command("open btcusd 1h")
    assert cmd["intent"] == "show" and cmd["symbol"] == "BTCUSD" and cmd["resolution"] == "1h"


def test_set_alert():
    cmd = parse_command("set alert at 65000 above")
    assert cmd["intent"] == "set_alert"
    assert cmd["symbol"] == "BTCUSD" and cmd["price"] == 65000.0 and cmd["direction"] == "above"
    cmd = parse_command("set gold alert at 2350 below")
    assert cmd["symbol"] == "XAUUSD" and cmd["price"] == 2350.0 and cmd["direction"] == "below"


def test_analysis_intents():
    assert parse_command("what is the bias")["intent"] == "bias"
    assert parse_command("analyze gold")["intent"] == "ai_summary"
    assert parse_command("give me a summary for bitcoin")["intent"] == "ai_summary"
    assert parse_command("help")["intent"] == "help"


def test_readouts():
    assert parse_command("read the price")["intent"] == "read_price"
    assert parse_command("read whales")["intent"] == "read_whales"
    assert parse_command("show liquidity heatmap")["intent"] == "show_panel"
    assert parse_command("show the heatmap")["intent"] == "show_panel"
    assert parse_command("switch to 7 minutes")["resolution"] == "7m"
    assert parse_command("read order book")["intent"] == "read_book"
    assert parse_command("what is the delta")["intent"] == "read_flow"
    unknown = parse_command("purple monkey dishwasher")
    assert unknown["intent"] == "unknown" and unknown["ok"] is False
    assert parse_command("")["ok"] is False
