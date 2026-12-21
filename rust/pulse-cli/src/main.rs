//! Pulse CLI: connects to the Python hub over WebSocket and prints live state.
//!
//! Examples:
//!   pulse-cli                                  live BTCUSD 5m view, alerts and status
//!   pulse-cli --symbol XAUUSD --resolution 15m
//!   pulse-cli --views 3                        print 3 snapshots and exit
//!   pulse-cli --command "what is the bias"     send one command, print the reply, exit

use futures_util::{SinkExt, StreamExt};
use pulse_core::{imbalance, local_indicators, parse_event, vwap, Event, View};
use serde_json::json;
use std::time::Duration;
use tokio_tungstenite::tungstenite::Message;

struct Args {
    url: String,
    symbol: String,
    resolution: String,
    command: Option<String>,
    views: usize,
}

fn parse_args() -> Args {
    let mut args = Args {
        url: "ws://127.0.0.1:3000/ws".to_string(),
        symbol: "BTCUSD".to_string(),
        resolution: "5m".to_string(),
        command: None,
        views: 0,
    };
    let mut it = std::env::args().skip(1);
    while let Some(flag) = it.next() {
        let mut next = || it.next().unwrap_or_default();
        match flag.as_str() {
            "--url" => args.url = next(),
            "--symbol" => args.symbol = next().to_uppercase(),
            "--resolution" => args.resolution = next(),
            "--command" => args.command = Some(next()),
            "--views" => args.views = next().parse().unwrap_or(0),
            "--help" | "-h" => {
                println!("Usage: pulse-cli [--url ws://127.0.0.1:3000/ws] [--symbol BTCUSD] [--resolution 5m] [--views N] [--command \"text\"]");
                std::process::exit(0);
            }
            other => {
                eprintln!("Unknown flag {other}. Try --help.");
                std::process::exit(2);
            }
        }
    }
    args
}

#[tokio::main]
async fn main() {
    let args = parse_args();
    let mut attempts = 0;
    loop {
        match run_once(&args).await {
            Ok(done) => {
                if done {
                    break;
                }
            }
            Err(err) => {
                attempts += 1;
                eprintln!("pulse-cli: {err}");
                if attempts >= 3 && args.views > 0 {
                    std::process::exit(1);
                }
                eprintln!("Retrying in 2s…");
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        }
    }
}

fn fmt(value: f64, decimals: u32) -> String {
    let s = format!("{value:.decimals$}", decimals = decimals as usize);
    // thousands separators
    let (int_part, frac) = match s.split_once('.') {
        Some((a, b)) => (a.to_string(), Some(b.to_string())),
        None => (s, None),
    };
    let negative = int_part.starts_with('-');
    let digits: String = int_part.trim_start_matches('-').to_string();
    let mut grouped = String::new();
    for (i, ch) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            grouped.push(',');
        }
        grouped.push(ch);
    }
    let sign = if negative { "-" } else { "" };
    match frac {
        Some(f) => format!("{sign}{grouped}.{f}"),
        None => format!("{sign}{grouped}"),
    }
}

fn print_view(view: &View) {
    let d = view.price_decimals;
    let price = view.ticker.price;
    let bias = if view.signal.bias.is_empty() { "neutral" } else { view.signal.bias.as_str() };
    let arrow = if view.ticker.change_pct >= 0.0 { "▲" } else { "▼" };
    let local = local_indicators(&view.candles);
    let vwap_line = vwap(&view.candles)
        .map(|v| format!(" rust_vwap={}", fmt(v, d)))
        .unwrap_or_default();
    let imb = imbalance(&view.order_book.bids, &view.order_book.asks, 0.004);
    println!(
        "[{} {} · {}] {} {arrow} {:+.2}%  bias={} score={:+.0}  rsi={}  delta={:+.2}{}  book_imb={:+.2}  whales={} net={:+.0}  heat_rows={} candles={}",
        view.symbol,
        view.resolution,
        if view.feed.is_empty() { "?" } else { &view.feed },
        fmt(price, d),
        view.ticker.change_pct,
        bias,
        view.signal.score,
        local.rsi14.map(|v| format!("{v:.1}")).unwrap_or_else(|| "—".into()),
        view.flow.delta,
        vwap_line,
        imb,
        view.whales.count,
        view.whales.net_notional,
        view.heatmap.rows.len(),
        view.candles.len(),
    );
    if let Some(top) = view.signal.reasons.first() {
        println!("    top reason: [{:+.0}] {}", top.points, top.note);
    }
}

async fn send_text<S>(write: &mut S, text: String) -> Result<(), String>
where
    S: SinkExt<Message, Error = tokio_tungstenite::tungstenite::Error> + Unpin,
{
    write
        .send(Message::Text(text.into()))
        .await
        .map_err(|e| format!("send failed: {e}"))
}

async fn run_once(args: &Args) -> Result<bool, String> {
    let (stream, _) = tokio_tungstenite::connect_async(&args.url)
        .await
        .map_err(|e| format!("cannot connect to {}: {e}", args.url))?;
    let (mut write, mut read) = stream.split();
    send_text(
        &mut write,
        json!({"type": "subscribe", "symbol": args.symbol, "resolution": args.resolution}).to_string(),
    )
    .await?;

    let mut views_seen = 0usize;
    let mut command_sent = false;

    loop {
        let msg = match tokio::time::timeout(Duration::from_secs(20), read.next()).await {
            Ok(Some(Ok(m))) => m,
            Ok(Some(Err(e))) => return Err(format!("socket error: {e}")),
            Ok(None) => return Err("server closed the connection".into()),
            Err(_) => {
                if args.command.is_some() && command_sent {
                    return Ok(true);
                }
                return Err("no data for 20s".into());
            }
        };
        let raw = match msg {
            Message::Text(text) => text.to_string(),
            Message::Close(_) => return Err("server closed the connection".into()),
            _ => continue,
        };
        match parse_event(&raw) {
            Event::Hello(hello) => {
                println!(
                    "connected: symbols=[{}] resolutions=[{}] llm={}",
                    hello.symbols.join(", "),
                    hello.resolutions.join(", "),
                    hello.llm
                );
                if let Some(cmd) = &args.command {
                    send_text(&mut write, json!({"type": "command", "text": cmd}).to_string()).await?;
                    command_sent = true;
                }
            }
            Event::View(view) => {
                print_view(&view);
                views_seen += 1;
                if views_seen >= args.views && args.views > 0 && args.command.is_none() {
                    return Ok(true);
                }
            }
            Event::Tick(tick) => {
                if views_seen == 0 {
                    println!("[tick] {} price={} bid={} ask={}", tick.symbol, tick.price, tick.bid, tick.ask);
                }
            }
            Event::Alert(alert) => {
                println!("[ALERT {}] {} — {}", alert.kind, alert.title, alert.message);
            }
            Event::CommandResult(result) => {
                let text = result.text.clone().filter(|t| !t.is_empty()).unwrap_or_else(|| result.speak.clone());
                println!("[command {}] {}", if result.ok { "ok" } else { "failed" }, text);
                if result.action.get("symbol").is_some() || result.action.get("resolution").is_some() {
                    println!("    action: {}", result.action);
                }
                if args.command.is_some() {
                    return Ok(true);
                }
            }
            Event::AiSummary(summary) => {
                println!("[ai summary · {}] {}", summary.source, summary.text);
                if args.command.is_some() {
                    return Ok(true);
                }
            }
            Event::Unknown(kind) => {
                if kind == "pong" {
                    continue;
                }
            }
        }
    }
}
