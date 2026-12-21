//! Wire types, message parsing and local analytics for the Pulse Rust clients.
//!
//! The Rust side never computes the AI bias itself. Python is the engine.
//! Rust keeps a fast local copy of the market state, validates the numbers
//! (for example VWAP and EMA) and draws them at full speed.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashMap;

pub mod analytics;
pub use analytics::*;

fn default_decimals() -> u32 {
    2
}

fn default_ratio() -> f64 {
    0.5
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Candle {
    pub time: i64,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub close: f64,
    #[serde(default)]
    pub volume: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Ticker {
    #[serde(default)]
    pub price: f64,
    #[serde(default)]
    pub bid: f64,
    #[serde(default)]
    pub ask: f64,
    #[serde(default)]
    pub spread: Option<f64>,
    #[serde(default)]
    pub change_pct: f64,
    #[serde(default)]
    pub high: f64,
    #[serde(default)]
    pub low: f64,
    #[serde(default)]
    pub volume: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct FlowBucket {
    #[serde(default)]
    pub time: i64,
    #[serde(default)]
    pub delta: f64,
    #[serde(default)]
    pub buy: f64,
    #[serde(default)]
    pub sell: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct CumDelta {
    #[serde(default)]
    pub time: i64,
    #[serde(default)]
    pub value: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Flow {
    #[serde(default)]
    pub delta_series: Vec<FlowBucket>,
    #[serde(default)]
    pub cum_delta_series: Vec<CumDelta>,
    #[serde(default)]
    pub delta: f64,
    #[serde(default)]
    pub cumulative_delta: f64,
    #[serde(default = "default_ratio")]
    pub buy_ratio: f64,
    #[serde(default)]
    pub buy_volume: f64,
    #[serde(default)]
    pub sell_volume: f64,
}

impl Default for Flow {
    fn default() -> Self {
        Self {
            delta_series: Vec::new(),
            cum_delta_series: Vec::new(),
            delta: 0.0,
            cumulative_delta: 0.0,
            buy_ratio: 0.5,
            buy_volume: 0.0,
            sell_volume: 0.0,
        }
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct OrderBookView {
    #[serde(default)]
    pub bids: Vec<(f64, f64)>,
    #[serde(default)]
    pub asks: Vec<(f64, f64)>,
    #[serde(default)]
    pub imbalance: f64,
    #[serde(default)]
    pub spread: Option<f64>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HeatmapRow {
    #[serde(default)]
    pub price: f64,
    #[serde(default)]
    pub bids: Vec<f64>,
    #[serde(default)]
    pub asks: Vec<f64>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct HeatmapWall {
    #[serde(default)]
    pub price: f64,
    #[serde(default)]
    pub side: String,
    #[serde(default)]
    pub size: f64,
    #[serde(default)]
    pub notional: f64,
    #[serde(default)]
    pub strength: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Heatmap {
    #[serde(default)]
    pub times: Vec<i64>,
    #[serde(default)]
    pub rows: Vec<HeatmapRow>,
    #[serde(default)]
    pub walls: Vec<HeatmapWall>,
    #[serde(default)]
    pub max: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct WhalePrint {
    #[serde(default)]
    pub time: i64,
    #[serde(default)]
    pub price: f64,
    #[serde(default)]
    pub size: f64,
    #[serde(default)]
    pub side: String,
    #[serde(default)]
    pub notional: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Whales {
    #[serde(default)]
    pub count: u64,
    #[serde(default)]
    pub net_notional: f64,
    #[serde(default)]
    pub threshold_notional: f64,
    #[serde(default)]
    pub buy_notional: f64,
    #[serde(default)]
    pub sell_notional: f64,
    #[serde(default)]
    pub prints: Vec<WhalePrint>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Reason {
    #[serde(default)]
    pub factor: String,
    #[serde(default)]
    pub points: f64,
    #[serde(default)]
    pub note: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct KeyLevel {
    #[serde(default)]
    pub price: f64,
    #[serde(default)]
    pub side: String,
    #[serde(default)]
    pub size: f64,
    #[serde(default)]
    pub notional: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Signal {
    #[serde(default)]
    pub score: f64,
    #[serde(default)]
    pub bias: String,
    #[serde(default)]
    pub confidence: f64,
    #[serde(default)]
    pub reasons: Vec<Reason>,
    #[serde(default)]
    pub key_levels: Vec<KeyLevel>,
    #[serde(default)]
    pub order_book_imbalance: f64,
    #[serde(default)]
    pub order_flow_delta: f64,
    #[serde(default)]
    pub cumulative_delta: f64,
    #[serde(default)]
    pub whale_net_notional: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Alert {
    #[serde(default)]
    pub time: i64,
    #[serde(default)]
    pub symbol: String,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub severity: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub message: String,
    #[serde(default)]
    pub price: f64,
    #[serde(default)]
    pub speak: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct View {
    #[serde(default)]
    pub symbol: String,
    #[serde(default)]
    pub resolution: String,
    #[serde(default)]
    pub feed: String,
    #[serde(default)]
    pub feed_note: Option<String>,
    #[serde(default)]
    pub server_time: i64,
    #[serde(default = "default_decimals")]
    pub price_decimals: u32,
    #[serde(default)]
    pub tick_size: f64,
    #[serde(default)]
    pub candles: Vec<Candle>,
    #[serde(default)]
    pub ticker: Ticker,
    #[serde(default)]
    pub flow: Flow,
    #[serde(default)]
    pub order_book: OrderBookView,
    #[serde(default)]
    pub heatmap: Heatmap,
    #[serde(default)]
    pub whales: Whales,
    #[serde(default)]
    pub signal: Signal,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub alerts: Vec<Alert>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Hello {
    #[serde(default)]
    pub symbols: Vec<String>,
    #[serde(default)]
    pub resolutions: Vec<String>,
    #[serde(default)]
    pub feed_notes: HashMap<String, String>,
    #[serde(default)]
    pub llm: bool,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct Tick {
    #[serde(default)]
    pub symbol: String,
    #[serde(default)]
    pub time: i64,
    #[serde(default)]
    pub price: f64,
    #[serde(default)]
    pub bid: f64,
    #[serde(default)]
    pub ask: f64,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct CommandResult {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub intent: String,
    #[serde(default)]
    pub speak: String,
    #[serde(default)]
    pub text: Option<String>,
    #[serde(default)]
    pub source: Option<String>,
    #[serde(default)]
    pub action: Value,
    #[serde(default)]
    pub symbol: Option<String>,
    #[serde(default)]
    pub resolution: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct AiSummary {
    #[serde(default)]
    pub symbol: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub source: String,
}

#[derive(Debug, Clone)]
pub enum Event {
    Hello(Hello),
    View(Box<View>),
    Tick(Tick),
    Alert(Alert),
    CommandResult(CommandResult),
    AiSummary(AiSummary),
    Unknown(String),
}

fn from_value<T: serde::de::DeserializeOwned>(value: Value) -> Option<T> {
    serde_json::from_value(value).ok()
}

/// Parse one WebSocket text frame from the Pulse server.
pub fn parse_event(text: &str) -> Event {
    let value: Value = match serde_json::from_str(text) {
        Ok(v) => v,
        Err(_) => return Event::Unknown(text.chars().take(80).collect()),
    };
    let kind = value.get("type").and_then(Value::as_str).unwrap_or("").to_string();
    match kind.as_str() {
        "hello" => from_value(value).map(Event::Hello).unwrap_or(Event::Unknown(kind)),
        "view" => from_value(value)
            .map(|v: View| Event::View(Box::new(v)))
            .unwrap_or(Event::Unknown(kind)),
        "tick" => from_value(value).map(Event::Tick).unwrap_or(Event::Unknown(kind)),
        "alert" => from_value(value).map(Event::Alert).unwrap_or(Event::Unknown(kind)),
        "command_result" => from_value(value)
            .map(Event::CommandResult)
            .unwrap_or(Event::Unknown(kind)),
        "ai_summary" => from_value(value).map(Event::AiSummary).unwrap_or(Event::Unknown(kind)),
        _ => Event::Unknown(kind),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SAMPLE_VIEW: &str = r#"{
        "type": "view", "symbol": "BTCUSD", "resolution": "5m", "feed": "delta", "price_decimals": 1,
        "ticker": {"price": 45573.0, "bid": 45572.5, "ask": 45573.0, "spread": 0.5, "change_pct": -1.2},
        "candles": [
            {"time": 1000, "open": 10.0, "high": 12.0, "low": 9.0, "close": 11.0, "volume": 5.0},
            {"time": 2000, "open": 11.0, "high": 13.0, "low": 10.0, "close": 12.0, "volume": 6.0}
        ],
        "flow": {"delta_series": [{"time": 1000, "delta": -2.5, "buy": 1.0, "sell": 3.5}], "cum_delta_series": [{"time": 1000, "value": -2.5}], "delta": -2.5, "cumulative_delta": -2.5, "buy_ratio": 0.42},
        "order_book": {"bids": [[45572.5, 2.0], [45572.0, 3.0]], "asks": [[45573.0, 1.0]], "imbalance": -0.2, "spread": 0.5},
        "heatmap": {"times": [1000, 2000], "rows": [{"price": 45572.5, "bids": [1.0, 2.0], "asks": [0.0, 0.0]}], "walls": [{"price": 45572.5, "side": "bid", "size": 30.0, "notional": 100.0, "strength": 6.0}], "max": 2.0},
        "whales": {"count": 2, "net_notional": 150000.0, "threshold_notional": 100000.0, "prints": [{"time": 1500, "price": 45560.0, "size": 2.5, "side": "buy", "notional": 113900.0}]},
        "signal": {"score": 33.0, "bias": "bullish", "confidence": 33.0, "reasons": [{"factor": "trend", "points": 20.0, "note": "Trend is up."}], "key_levels": [{"price": 45500.0, "side": "support", "size": 5.0}]},
        "summary": "BTCUSD bias is bullish.",
        "alerts": [{"time": 1600, "symbol": "BTCUSD", "kind": "whale", "title": "Whale buy print", "message": "2.5 units", "price": 45560.0, "speak": "Whale buy print."}]
    }"#;

    #[test]
    fn parses_full_view() {
        match parse_event(SAMPLE_VIEW) {
            Event::View(view) => {
                assert_eq!(view.symbol, "BTCUSD");
                assert_eq!(view.price_decimals, 1);
                assert_eq!(view.candles.len(), 2);
                assert_eq!(view.ticker.price, 45573.0);
                assert_eq!(view.order_book.bids.len(), 2);
                assert_eq!(view.order_book.bids[0], (45572.5, 2.0));
                assert_eq!(view.heatmap.rows[0].bids, vec![1.0, 2.0]);
                assert_eq!(view.heatmap.walls[0].side, "bid");
                assert_eq!(view.whales.count, 2);
                assert_eq!(view.signal.bias, "bullish");
                assert_eq!(view.signal.reasons[0].points, 20.0);
                assert_eq!(view.alerts.len(), 1);
                assert_eq!(view.flow.delta_series[0].delta, -2.5);
                assert!((view.flow.buy_ratio - 0.42).abs() < 1e-9);
            }
            other => panic!("expected view, got {other:?}"),
        }
    }

    #[test]
    fn parses_small_messages() {
        match parse_event(r#"{"type":"hello","symbols":["BTCUSD","XAUUSD"],"resolutions":["1m","5m"],"llm":false}"#) {
            Event::Hello(h) => {
                assert_eq!(h.symbols, vec!["BTCUSD", "XAUUSD"]);
                assert_eq!(h.resolutions, vec!["1m", "5m"]);
            }
            other => panic!("expected hello, got {other:?}"),
        }
        match parse_event(r#"{"type":"tick","symbol":"BTCUSD","time":1,"price":10.5,"bid":10.0,"ask":11.0}"#) {
            Event::Tick(t) => {
                assert_eq!(t.symbol, "BTCUSD");
                assert_eq!(t.price, 10.5);
            }
            other => panic!("expected tick, got {other:?}"),
        }
        match parse_event(r#"{"type":"alert","kind":"price","title":"Crossed","message":"now 100","speak":"Crossed. now 100"}"#) {
            Event::Alert(a) => {
                assert_eq!(a.kind, "price");
                assert_eq!(a.speak, "Crossed. now 100");
            }
            other => panic!("expected alert, got {other:?}"),
        }
        match parse_event(r#"{"type":"command_result","ok":true,"intent":"show","speak":"Showing XAUUSD.","action":{"symbol":"XAUUSD","resolution":"15m"}}"#) {
            Event::CommandResult(c) => {
                assert!(c.ok);
                assert_eq!(c.action["symbol"], "XAUUSD");
            }
            other => panic!("expected command_result, got {other:?}"),
        }
        assert!(matches!(parse_event(r#"{"type":"pong"}"#), Event::Unknown(_)));
        assert!(matches!(parse_event("not json"), Event::Unknown(_)));
    }

    #[test]
    fn parses_minimal_view_with_defaults() {
        match parse_event(r#"{"type":"view","symbol":"XAUUSD","resolution":"1m"}"#) {
            Event::View(v) => {
                assert_eq!(v.price_decimals, 2);
                assert!(v.candles.is_empty());
                assert!((v.flow.buy_ratio - 0.5).abs() < 1e-9);
            }
            other => panic!("expected view, got {other:?}"),
        }
    }
}
