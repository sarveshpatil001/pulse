"""Runtime settings. All values can be set with environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class SymbolConfig:
    symbol: str
    feed: str
    tick_size: float
    price_decimals: int
    qty_decimals: int
    whale_notional: float
    start_price: float
    contract_value: float = 1.0


@dataclass(frozen=True)
class Settings:
    feed_default: str = "demo"
    host: str = "0.0.0.0"
    port: int = 8080
    demo_speed: float = 1.0
    resolutions: tuple[str, ...] = ("1m", "5m", "15m", "1h", "4h")
    history_bars: int = 400
    max_candles: int = 1500
    view_candles: int = 180
    heatmap_columns: int = 48
    heatmap_levels: int = 36
    heatmap_interval_ms: int = 1000
    flow_trades: int = 20000
    whale_history: int = 60
    broadcast_ms: int = 1000
    tick_ms: int = 200
    delta_rest: str = "https://api.india.delta.exchange"
    delta_ws_public: str = "wss://public-socket.india.delta.exchange"
    delta_testnet: bool = False
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_api_key: str = ""
    whale_alert_key: str = ""
    symbols: dict[str, SymbolConfig] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        default_feed = _env("PULSE_FEED", "demo").lower()
        delta_testnet = _env("PULSE_DELTA_TESTNET", "0") in ("1", "true", "yes")
        delta_rest = _env(
            "PULSE_DELTA_REST",
            "https://cdn-ind.testnet.deltaex.org" if delta_testnet else "https://api.india.delta.exchange",
        )
        delta_ws = _env(
            "PULSE_DELTA_WS",
            "wss://socket-ind-pub.testnet.deltaex.org" if delta_testnet else "wss://public-socket.india.delta.exchange",
        )
        try:
            port = int(_env("PULSE_PORT", "8080"))
        except ValueError:
            port = 8080
        try:
            speed = float(_env("PULSE_DEMO_SPEED", "1"))
        except ValueError:
            speed = 1.0
        symbols = {
            "BTCUSD": SymbolConfig(
                symbol="BTCUSD",
                feed=_env("PULSE_BTC_FEED", default_feed).lower(),
                tick_size=0.5,
                price_decimals=1,
                qty_decimals=3,
                whale_notional=_env_float("PULSE_BTC_WHALE_USD", 100_000.0),
                start_price=64250.0,
                contract_value=_env_float("PULSE_BTC_CONTRACT_VALUE", 0.001),
            ),
            "XAUUSD": SymbolConfig(
                symbol="XAUUSD",
                feed=_env("PULSE_XAU_FEED", default_feed).lower(),
                tick_size=0.1,
                price_decimals=2,
                qty_decimals=2,
                whale_notional=_env_float("PULSE_XAU_WHALE_USD", 150_000.0),
                start_price=2358.4,
                contract_value=_env_float("PULSE_XAU_CONTRACT_VALUE", 1.0),
            ),
        }
        return cls(
            feed_default=default_feed,
            host=_env("PULSE_HOST", "0.0.0.0"),
            port=port,
            demo_speed=speed,
            delta_rest=delta_rest.rstrip("/"),
            delta_ws_public=delta_ws,
            delta_testnet=delta_testnet,
            llm_base_url=_env("PULSE_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            llm_model=_env("PULSE_LLM_MODEL", "gpt-4o-mini"),
            llm_api_key=_env("PULSE_LLM_API_KEY", _env("OPENAI_API_KEY", "")),
            whale_alert_key=_env("WHALE_ALERT_API_KEY", ""),
            symbols=symbols,
        )


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


RESOLUTION_MS: dict[str, int] = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}

FLOW_BUCKET_MS: dict[str, int] = {
    "1m": 60_000,
    "3m": 60_000,
    "5m": 60_000,
    "15m": 180_000,
    "30m": 300_000,
    "1h": 300_000,
    "2h": 600_000,
    "4h": 900_000,
    "1d": 3_600_000,
}

RESOLUTION_ALIASES: dict[str, str] = {
    "1": "1m", "1min": "1m", "1m": "1m", "m1": "1m",
    "3": "3m", "3m": "3m", "m3": "3m",
    "5": "5m", "5min": "5m", "5m": "5m", "m5": "5m",
    "15": "15m", "15min": "15m", "15m": "15m", "m15": "15m",
    "30": "30m", "30m": "30m", "m30": "30m",
    "60": "1h", "1h": "1h", "h1": "1h", "1hr": "1h", "1hour": "1h",
    "2h": "2h", "h2": "2h",
    "4h": "4h", "h4": "4h", "4hour": "4h",
    "1d": "1d", "d1": "1d", "daily": "1d", "day": "1d",
}


def normalize_resolution(value: str) -> str | None:
    return RESOLUTION_ALIASES.get(value.strip().lower())
