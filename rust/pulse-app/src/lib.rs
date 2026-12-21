//! Pulse desktop app: Rust + egui client for the Python market hub.
//!
//! It connects to ws://127.0.0.1:3000/ws (or PULSE_WS_URL), shows the live
//! chart, liquidity heatmap, order book, whale flow, AI bias and alerts,
//! and sends text/voice-transcript commands back to the hub.
//!
//! The whole UI is drawn in Rust with egui (no web view, no JavaScript).

use eframe::egui::{self, Align2, Color32, FontId, Pos2, Rect, Stroke, Vec2};
use futures_util::{SinkExt, StreamExt};
use pulse_core::{
    alert_crossed, imbalance, local_indicators, parse_event, Alert, Event, View,
};
use serde_json::json;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::sync::mpsc::{unbounded_channel, UnboundedReceiver, UnboundedSender};
use tokio_tungstenite::tungstenite::Message;

const BG: Color32 = Color32::from_rgb(10, 14, 21);
const PANEL: Color32 = Color32::from_rgb(16, 21, 31);
const PANEL_2: Color32 = Color32::from_rgb(20, 27, 40);
const BORDER: Color32 = Color32::from_rgb(30, 40, 57);
const TEXT: Color32 = Color32::from_rgb(230, 237, 247);
const MUTED: Color32 = Color32::from_rgb(139, 152, 173);
const GREEN: Color32 = Color32::from_rgb(34, 197, 94);
const RED: Color32 = Color32::from_rgb(239, 68, 68);
const TEAL: Color32 = Color32::from_rgb(45, 212, 191);
const AMBER: Color32 = Color32::from_rgb(245, 158, 11);
const VIOLET: Color32 = Color32::from_rgb(192, 132, 252);

#[derive(Clone, Default)]
struct Shared {
    connected: bool,
    symbols: Vec<String>,
    resolutions: Vec<String>,
    symbol: String,
    resolution: String,
    view: Option<View>,
    price: f64,
    bid: f64,
    ask: f64,
    alerts: Vec<Alert>,
    reply: String,
    ai_text: Option<String>,
    error: Option<String>,
    /// Client-side price alerts: (rule id, symbol, direction, price).
    rules: Vec<(u32, String, String, f64)>,
    next_rule_id: u32,
}

enum ClientCommand {
    Subscribe { symbol: String, resolution: String },
    Command(String),
    AiSummary,
}

fn spawn_ws(
    url: String,
    shared: Arc<Mutex<Shared>>,
    mut rx: UnboundedReceiver<ClientCommand>,
) {
    std::thread::spawn(move || {
        let rt = match tokio::runtime::Builder::new_current_thread().enable_all().build() {
            Ok(rt) => rt,
            Err(e) => {
                shared.lock().unwrap().error = Some(format!("runtime error: {e}"));
                return;
            }
        };
        rt.block_on(async move {
            let mut symbol = "BTCUSD".to_string();
            let mut resolution = "5m".to_string();
            let mut last_price = 0.0_f64;
            loop {
                match tokio_tungstenite::connect_async(&url).await {
                    Ok((stream, _)) => {
                        let (mut write, mut read) = stream.split();
                        {
                            let mut s = shared.lock().unwrap();
                            s.connected = true;
                            s.error = None;
                        }
                        let sub = json!({"type":"subscribe","symbol":symbol,"resolution":resolution}).to_string();
                        if write.send(Message::Text(sub.into())).await.is_err() {
                            continue;
                        }
                        loop {
                            tokio::select! {
                                incoming = read.next() => {
                                    let raw = match incoming {
                                        Some(Ok(Message::Text(text))) => text.to_string(),
                                        Some(Ok(Message::Close(_))) | None => break,
                                        Some(Ok(_)) => continue,
                                        Some(Err(e)) => {
                                            shared.lock().unwrap().error = Some(format!("socket error: {e}"));
                                            break;
                                        }
                                    };
                                    let mut resubscribe = false;
                                    {
                                        let mut s = shared.lock().unwrap();
                                        match parse_event(&raw) {
                                            Event::Hello(hello) => {
                                                if !hello.symbols.is_empty() { s.symbols = hello.symbols; }
                                                if !hello.resolutions.is_empty() { s.resolutions = hello.resolutions; }
                                            }
                                            Event::View(view) => {
                                                let v = *view;
                                                s.price = v.ticker.price;
                                                s.bid = v.ticker.bid;
                                                s.ask = v.ticker.ask;
                                                s.symbol = v.symbol.clone();
                                                s.resolution = v.resolution.clone();
                                                // copy the freshest hub alerts into the local list
                                                for a in &v.alerts {
                                                    if !s.alerts.iter().any(|x| x.time == a.time && x.title == a.title) {
                                                        s.alerts.push(a.clone());
                                                    }
                                                }
                                                if s.alerts.len() > 40 { let extra = s.alerts.len() - 40; s.alerts.drain(0..extra); }
                                                symbol = v.symbol.clone();
                                                resolution = v.resolution.clone();
                                                s.view = Some(v);
                                            }
                                            Event::Tick(tick) => {
                                                if tick.symbol == symbol {
                                                    last_price = tick.price;
                                                    s.price = tick.price;
                                                    s.bid = tick.bid;
                                                    s.ask = tick.ask;
                                                    let fired: Vec<usize> = s.rules.iter().enumerate()
                                                        .filter(|(_, r)| r.1 == tick.symbol && alert_crossed(&r.2, r.3, tick.price))
                                                        .map(|(i, _)| i).collect();
                                                    for i in fired.iter().rev() {
                                                        let rule = s.rules.remove(*i);
                                                        s.alerts.push(Alert {
                                                            time: tick.time,
                                                            symbol: rule.1.clone(),
                                                            kind: "price".into(),
                                                            severity: "high".into(),
                                                            title: format!("{} crossed {} {}", rule.1, rule.2, rule.3),
                                                            message: format!("Price is now {:.1}", tick.price),
                                                            price: tick.price,
                                                            speak: format!("{} crossed {} {}. Price is now {:.1}.", rule.1, rule.2, rule.3, tick.price),
                                                        });
                                                    }
                                                }
                                            }
                                            Event::Alert(alert) => {
                                                s.alerts.push(alert);
                                                if s.alerts.len() > 40 { s.alerts.remove(0); }
                                            }
                                            Event::CommandResult(result) => {
                                                if let Some(sym) = result.action.get("symbol").and_then(|v| v.as_str()) {
                                                    if sym != symbol { symbol = sym.to_string(); resubscribe = true; }
                                                }
                                                if let Some(res) = result.action.get("resolution").and_then(|v| v.as_str()) {
                                                    if res != resolution { resolution = res.to_string(); resubscribe = true; }
                                                }
                                                if let Some(rule) = result.action.get("alert") {
                                                    if let (Some(sym), Some(price), Some(dir)) = (
                                                        rule.get("symbol").and_then(|v| v.as_str()),
                                                        rule.get("price").and_then(|v| v.as_f64()),
                                                        rule.get("direction").and_then(|v| v.as_str()),
                                                    ) {
                                                        let id = s.next_rule_id;
                                                        s.next_rule_id += 1;
                                                        s.rules.push((id, sym.to_string(), dir.to_string(), price));
                                                    }
                                                }
                                                s.reply = result.text.clone().filter(|t| !t.is_empty()).unwrap_or_else(|| result.speak.clone());
                                                if result.text.is_some() { s.ai_text = result.text.clone(); }
                                            }
                                            Event::AiSummary(summary) => {
                                                s.ai_text = Some(summary.text.clone());
                                                s.reply = summary.text;
                                            }
                                            Event::Unknown(_) => {}
                                        }
                                    }
                                    if resubscribe {
                                        let m = json!({"type":"subscribe","symbol":symbol,"resolution":resolution}).to_string();
                                        if write.send(Message::Text(m.into())).await.is_err() { break; }
                                    }
                                }
                                cmd = rx.recv() => {
                                    match cmd {
                                        Some(ClientCommand::Subscribe { symbol: sym, resolution: res }) => {
                                            symbol = sym;
                                            resolution = res;
                                            let m = json!({"type":"subscribe","symbol":symbol,"resolution":resolution}).to_string();
                                            if write.send(Message::Text(m.into())).await.is_err() { break; }
                                        }
                                        Some(ClientCommand::Command(text)) => {
                                            let m = json!({"type":"command","text":text}).to_string();
                                            if write.send(Message::Text(m.into())).await.is_err() { break; }
                                        }
                                        Some(ClientCommand::AiSummary) => {
                                            let m = json!({"type":"ai_summary"}).to_string();
                                            if write.send(Message::Text(m.into())).await.is_err() { break; }
                                        }
                                        None => break,
                                    }
                                }
                            }
                        }
                        shared.lock().unwrap().connected = false;
                    }
                    Err(e) => {
                        let mut s = shared.lock().unwrap();
                        s.connected = false;
                        s.error = Some(format!("Cannot reach {url}: {e}"));
                    }
                }
                let _ = last_price;
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        });
    });
}

struct PulseApp {
    shared: Arc<Mutex<Shared>>,
    tx: UnboundedSender<ClientCommand>,
    command: String,
    symbol: String,
    resolution: String,
}

impl PulseApp {
    fn new(cc: &eframe::CreationContext<'_>, url: String) -> Self {
        cc.egui_ctx.set_visuals(egui::Visuals::dark());
        let shared = Arc::new(Mutex::new(Shared::default()));
        let (tx, rx) = unbounded_channel();
        spawn_ws(url, shared.clone(), rx);
        Self {
            shared,
            tx,
            command: String::new(),
            symbol: "BTCUSD".into(),
            resolution: "5m".into(),
        }
    }

    fn send_command(&self, text: &str) {
        let text = text.trim().to_string();
        if !text.is_empty() {
            let _ = self.tx.send(ClientCommand::Command(text));
        }
    }

    fn subscribe(&mut self, symbol: String, resolution: String) {
        self.symbol = symbol.clone();
        self.resolution = resolution.clone();
        let _ = self.tx.send(ClientCommand::Subscribe { symbol, resolution });
    }
}

fn fmt_num(value: f64, decimals: u32) -> String {
    let s = format!("{value:.decimals$}", decimals = decimals as usize);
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

fn fmt_usd(v: f64) -> String {
    let sign = if v >= 0.0 { "+$" } else { "-$" };
    format!("{sign}{}", fmt_num(v.abs().round(), 0))
}

fn bias_color(bias: &str) -> Color32 {
    match bias {
        "bullish" => GREEN,
        "bearish" => RED,
        _ => AMBER,
    }
}

fn draw_chart(ui: &mut egui::Ui, view: &View, height: f32) -> f32 {
    let width = ui.available_width();
    let (response, painter) = ui.allocate_painter(Vec2::new(width, height), egui::Sense::hover());
    let rect = response.rect;
    painter.rect_filled(rect, 0.0, BG);
    painter.rect_stroke(rect, 0.0, Stroke::new(1.0_f32, BORDER));
    if view.candles.is_empty() {
        painter.text(rect.center(), Align2::CENTER_CENTER, "Waiting for candles…", FontId::proportional(14.0), MUTED);
        return height;
    }
    let d = view.price_decimals;
    let pad_r = 70.0;
    let plot = Rect::from_min_max(rect.min + Vec2::new(6.0, 14.0), rect.max - Vec2::new(pad_r, 6.0));
    let mut lo = f64::INFINITY;
    let mut hi = f64::NEG_INFINITY;
    for c in &view.candles {
        lo = lo.min(c.low);
        hi = hi.max(c.high);
    }
    let span = if (hi - lo).abs() < 1e-12 { hi.abs() * 0.001 + 1.0 } else { hi - lo };
    lo -= span * 0.06;
    hi += span * 0.06;
    let y = |p: f64| plot.bottom() - ((p - lo) / (hi - lo)) as f32 * plot.height();
    let n = view.candles.len();
    let slot = plot.width() / n as f32;
    let x = |i: usize| plot.left() + slot * i as f32 + slot / 2.0;
    let body_w = (slot * 0.66).clamp(1.5, 12.0);

    // grid + price labels
    for k in 0..=4 {
        let price = hi - (hi - lo) * k as f64 / 4.0;
        let yy = y(price);
        painter.line_segment([Pos2::new(plot.left(), yy), Pos2::new(plot.right(), yy)], Stroke::new(1.0_f32, Color32::from_rgb(26, 34, 49)));
        painter.text(Pos2::new(plot.right() + 6.0, yy), Align2::LEFT_CENTER, fmt_num(price, d), FontId::monospace(11.0), MUTED);
    }
    // candles
    for (i, c) in view.candles.iter().enumerate() {
        let color = if c.close >= c.open { GREEN } else { RED };
        let cx = x(i);
        painter.line_segment([Pos2::new(cx, y(c.high)), Pos2::new(cx, y(c.low))], Stroke::new(1.0_f32, color));
        let top = y(c.open.max(c.close));
        let bottom = y(c.open.min(c.close));
        let body = Rect::from_min_max(Pos2::new(cx - body_w / 2.0, top), Pos2::new(cx + body_w / 2.0, bottom.max(top + 1.0)));
        painter.rect_filled(body, 0.0, color);
    }
    // local VWAP line computed in Rust
    if let Some(v) = local_indicators(&view.candles).vwap {
        let yy = y(v);
        if yy >= plot.top() && yy <= plot.bottom() {
            painter.line_segment([Pos2::new(plot.left(), yy), Pos2::new(plot.right(), yy)], Stroke::new(1.0_f32, VIOLET));
            painter.text(Pos2::new(plot.left() + 4.0, yy - 6.0), Align2::LEFT_BOTTOM, format!("VWAP {}", fmt_num(v, d)), FontId::monospace(10.0), VIOLET);
        }
    }
    // last price line
    let last = view.candles.last().unwrap();
    let ly = y(last.close);
    painter.line_segment([Pos2::new(plot.left(), ly), Pos2::new(plot.right(), ly)], Stroke::new(1.0_f32, TEAL));
    let tag = Rect::from_min_size(Pos2::new(plot.right() + 2.0, ly - 9.0), Vec2::new(pad_r - 6.0, 18.0));
    painter.rect_filled(tag, 0.0, Color32::from_rgb(13, 59, 54));
    painter.text(tag.center(), Align2::CENTER_CENTER, fmt_num(last.close, d), FontId::monospace(11.0), Color32::from_rgb(156, 243, 232));
    painter.text(Pos2::new(rect.left() + 8.0, rect.top() + 4.0), Align2::LEFT_TOP,
        format!("{} · {} · {}", view.symbol, view.resolution, if view.feed.is_empty() { "?" } else { &view.feed }),
        FontId::monospace(11.0), MUTED);
    height
}

fn draw_heatmap(ui: &mut egui::Ui, view: &View, height: f32) {
    let width = ui.available_width();
    let (response, painter) = ui.allocate_painter(Vec2::new(width, height), egui::Sense::hover());
    let rect = response.rect;
    painter.rect_filled(rect, 0.0, BG);
    painter.rect_stroke(rect, 0.0, Stroke::new(1.0_f32, BORDER));
    let hm = &view.heatmap;
    let cols = hm.times.len();
    if hm.rows.is_empty() || cols == 0 {
        painter.text(rect.center(), Align2::CENTER_CENTER, "Collecting order book snapshots…", FontId::proportional(13.0), MUTED);
        return;
    }
    let pad_r = 70.0;
    let plot = Rect::from_min_max(rect.min + Vec2::new(4.0, 4.0), rect.max - Vec2::new(pad_r, 4.0));
    let rows = hm.rows.len();
    let cw = plot.width() / cols as f32;
    let ch = plot.height() / rows as f32;
    let max = hm.max.max(1e-9);
    // rows are ascending by price; draw the highest price at the top
    let mut order: Vec<usize> = (0..rows).collect();
    order.sort_by(|a, b| hm.rows[*b].price.partial_cmp(&hm.rows[*a].price).unwrap_or(std::cmp::Ordering::Equal));
    for (r, idx) in order.iter().enumerate() {
        let row = &hm.rows[*idx];
        for c in 0..cols {
            let x0 = plot.left() + c as f32 * cw;
            let y0 = plot.top() + r as f32 * ch;
            let cell = Rect::from_min_size(Pos2::new(x0, y0), Vec2::new(cw.ceil(), ch.ceil()));
            let bid = *row.bids.get(c).unwrap_or(&0.0);
            let ask = *row.asks.get(c).unwrap_or(&0.0);
            if bid > 0.0 {
                let a = ((bid / max) as f32).powf(0.45);
                painter.rect_filled(cell, 0.0, Color32::from_rgba_unmultiplied(45, 212, 191, (30.0 + a * 220.0) as u8));
            } else if ask > 0.0 {
                let a = ((ask / max) as f32).powf(0.45);
                painter.rect_filled(cell, 0.0, Color32::from_rgba_unmultiplied(251, 146, 60, (30.0 + a * 220.0) as u8));
            }
        }
    }
    // price labels
    let step = (rows / 6).max(1);
    for (r, idx) in order.iter().enumerate() {
        if r % step != 0 { continue; }
        let price = hm.rows[*idx].price;
        let color = if price <= view.ticker.price { Color32::from_rgb(94, 234, 212) } else { Color32::from_rgb(253, 186, 116) };
        painter.text(Pos2::new(plot.right() + 6.0, plot.top() + r as f32 * ch + ch / 2.0), Align2::LEFT_CENTER, fmt_num(price, view.price_decimals), FontId::monospace(10.0), color);
    }
    let walls: Vec<String> = hm.walls.iter().take(3).map(|w| format!("{} {} ({:.1}x)", w.side.to_uppercase(), fmt_num(w.price, view.price_decimals), w.strength)).collect();
    if !walls.is_empty() {
        painter.text(Pos2::new(rect.left() + 6.0, rect.bottom() - 4.0), Align2::LEFT_BOTTOM, format!("Walls: {}", walls.join("  ·  ")), FontId::monospace(10.0), TEXT);
    }
}

impl eframe::App for PulseApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        ctx.request_repaint_after(Duration::from_millis(120));
        let snap = self.shared.lock().unwrap().clone();
        let decimals = snap.view.as_ref().map(|v| v.price_decimals).unwrap_or(2);

        egui::TopBottomPanel::top("top").frame(egui::Frame::none().fill(PANEL).inner_margin(10.0)).show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new("◉ Pulse").strong().size(18.0).color(TEXT));
                ui.add_space(8.0);
                let symbols = if snap.symbols.is_empty() { vec!["BTCUSD".to_string(), "XAUUSD".to_string()] } else { snap.symbols.clone() };
                for sym in symbols {
                    let selected = sym == self.symbol;
                    if ui.selectable_label(selected, sym.as_str()).clicked() && !selected {
                        self.subscribe(sym.clone(), self.resolution.clone());
                    }
                }
                ui.add_space(10.0);
                ui.label(egui::RichText::new(fmt_num(snap.price, decimals)).monospace().strong().size(21.0).color(TEXT));
                if let Some(v) = &snap.view {
                    let up = v.ticker.change_pct >= 0.0;
                    ui.label(egui::RichText::new(format!("{}{:.2}%", if up { "+" } else { "" }, v.ticker.change_pct)).monospace().color(if up { GREEN } else { RED }));
                    ui.label(egui::RichText::new(format!("bid {} · ask {}", fmt_num(snap.bid, decimals), fmt_num(snap.ask, decimals))).monospace().size(12.0).color(MUTED));
                }
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if snap.connected {
                        ui.label(egui::RichText::new("● connected").color(GREEN).size(12.0));
                    } else {
                        ui.label(egui::RichText::new("○ connecting…").color(AMBER).size(12.0));
                    }
                });
            });
            if let Some(err) = &snap.error {
                ui.label(egui::RichText::new(err).color(RED).size(11.0));
            }
        });

        egui::TopBottomPanel::bottom("voice").frame(egui::Frame::none().fill(PANEL).inner_margin(10.0)).show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new("Voice / command").size(12.0).color(MUTED));
                let edit = egui::TextEdit::singleline(&mut self.command).hint_text("show gold · what is the bias · set alert at 65000 above");
                let resp = ui.add_sized([ui.available_width() - 150.0, 26.0], edit);
                let submit = ui.button("Send").clicked() || (resp.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter)));
                if submit {
                    let text = self.command.clone();
                    self.command.clear();
                    self.send_command(&text);
                }
                if ui.button("✦ AI").clicked() {
                    let _ = self.tx.send(ClientCommand::AiSummary);
                }
            });
            ui.horizontal_wrapped(|ui| {
                for quick in ["What is the bias?", "Analyze bitcoin", "Read whales", "Read the heatmap", "Show gold 15 minutes", "Help"] {
                    if ui.small_button(quick).clicked() {
                        self.send_command(quick);
                    }
                }
            });
            if !snap.reply.is_empty() {
                ui.label(egui::RichText::new(format!("Pulse: {}", snap.reply)).size(12.0).color(Color32::from_rgb(203, 213, 225)));
            }
        });

        egui::SidePanel::right("side").frame(egui::Frame::none().fill(PANEL).inner_margin(10.0)).default_width(340.0).show(ctx, |ui| {
            egui::ScrollArea::vertical().show(ui, |ui| {
                if let Some(v) = &snap.view {
                    ui.label(egui::RichText::new("AI BIAS ENGINE").size(11.0).strong().color(MUTED));
                    ui.horizontal(|ui| {
                        let bias = if v.signal.bias.is_empty() { "neutral" } else { v.signal.bias.as_str() };
                        ui.label(egui::RichText::new(bias.to_uppercase()).size(20.0).strong().color(bias_color(bias)));
                        ui.label(egui::RichText::new(format!("score {:+.0} · confidence {:.0}%", v.signal.score, v.signal.confidence)).monospace().size(12.0).color(MUTED));
                    });
                    ui.add_space(4.0);
                    for r in v.signal.reasons.iter().take(8) {
                        let positive = r.points > 0.0;
                        ui.horizontal_wrapped(|ui| {
                            ui.label(egui::RichText::new(format!("{:+.0}", r.points)).monospace().strong().color(if positive { GREEN } else { RED }));
                            ui.label(egui::RichText::new(&r.note).size(12.0).color(TEXT));
                        });
                    }
                    if let Some(text) = &snap.ai_text {
                        ui.add_space(6.0);
                        egui::Frame::none().fill(PANEL_2).inner_margin(8.0).show(ui, |ui| {
                            ui.label(egui::RichText::new(text).size(12.0).color(Color32::from_rgb(203, 213, 225)));
                        });
                    }

                    ui.add_space(12.0);
                    ui.label(egui::RichText::new("ORDER BOOK").size(11.0).strong().color(MUTED));
                    let imb = imbalance(&v.order_book.bids, &v.order_book.asks, 0.004);
                    ui.label(egui::RichText::new(format!("engine {:+.2} · rust {:+.2} · spread {}", v.order_book.imbalance, imb, v.order_book.spread.map(|s| fmt_num(s, decimals)).unwrap_or_else(|| "—".into()))).monospace().size(11.0).color(MUTED));
                    let max_size = v.order_book.bids.iter().chain(v.order_book.asks.iter()).take(10).map(|l| l.1).fold(1e-9, f64::max);
                    for (p, s) in v.order_book.asks.iter().take(6).rev() {
                        ui.horizontal(|ui| {
                            ui.label(egui::RichText::new(fmt_num(*p, decimals)).monospace().size(12.0).color(RED));
                            ui.label(egui::RichText::new(format!("{s:.3}")).monospace().size(12.0).color(TEXT));
                            let frac = (*s / max_size) as f32;
                            let (bar, _) = ui.allocate_exact_size(Vec2::new(90.0, 8.0), egui::Sense::hover());
                            ui.painter().rect_filled(Rect::from_min_size(bar.min, Vec2::new(90.0 * frac, 8.0)), 0.0, Color32::from_rgba_unmultiplied(239, 68, 68, 120));
                        });
                    }
                    for (p, s) in v.order_book.bids.iter().take(6) {
                        ui.horizontal(|ui| {
                            ui.label(egui::RichText::new(fmt_num(*p, decimals)).monospace().size(12.0).color(GREEN));
                            ui.label(egui::RichText::new(format!("{s:.3}")).monospace().size(12.0).color(TEXT));
                            let frac = (*s / max_size) as f32;
                            let (bar, _) = ui.allocate_exact_size(Vec2::new(90.0, 8.0), egui::Sense::hover());
                            ui.painter().rect_filled(Rect::from_min_size(bar.min, Vec2::new(90.0 * frac, 8.0)), 0.0, Color32::from_rgba_unmultiplied(34, 197, 94, 120));
                        });
                    }

                    ui.add_space(12.0);
                    ui.label(egui::RichText::new("WHALE FLOW").size(11.0).strong().color(MUTED));
                    ui.label(egui::RichText::new(format!("{} prints · net {}", v.whales.count, fmt_usd(v.whales.net_notional))).monospace().size(12.0).color(if v.whales.net_notional >= 0.0 { GREEN } else { RED }));
                    for p in v.whales.prints.iter().take(6) {
                        let color = if p.side == "buy" { GREEN } else { RED };
                        ui.label(egui::RichText::new(format!("{}  {} · {:.3}  {}", p.side.to_uppercase(), fmt_num(p.price, decimals), p.size, fmt_usd(p.notional).trim_start_matches('+'))).monospace().size(11.0).color(color));
                    }
                } else {
                    ui.label(egui::RichText::new("Waiting for the first snapshot…").color(MUTED));
                }

                ui.add_space(12.0);
                ui.label(egui::RichText::new("ALERTS").size(11.0).strong().color(MUTED));
                if snap.alerts.is_empty() {
                    ui.label(egui::RichText::new("No alerts yet.").size(12.0).color(MUTED));
                }
                for a in snap.alerts.iter().rev().take(6) {
                    let color = match a.kind.as_str() { "whale" => VIOLET, "price" => GREEN, _ => AMBER };
                    ui.label(egui::RichText::new(format!("• {} — {}", a.title, a.message)).size(12.0).color(color));
                }
            });
        });

        egui::CentralPanel::default().frame(egui::Frame::none().fill(BG).inner_margin(8.0)).show(ctx, |ui| {
            // resolution chips
            ui.horizontal(|ui| {
                let resolutions = if snap.resolutions.is_empty() { vec!["1m".to_string(), "5m".to_string(), "15m".to_string(), "1h".to_string(), "4h".to_string()] } else { snap.resolutions.clone() };
                for res in resolutions {
                    let selected = res == self.resolution;
                    if ui.selectable_label(selected, res.as_str()).clicked() && !selected {
                        self.subscribe(self.symbol.clone(), res.clone());
                    }
                }
                if let Some(v) = &snap.view {
                    let local = local_indicators(&v.candles);
                    ui.label(egui::RichText::new(format!(
                        "RSI {:.1} · EMA20 {} · VWAP {}",
                        local.rsi14.unwrap_or(f64::NAN),
                        local.ema20.map(|x| fmt_num(x, decimals)).unwrap_or_else(|| "—".into()),
                        local.vwap.map(|x| fmt_num(x, decimals)).unwrap_or_else(|| "—".into()),
                    )).monospace().size(11.0).color(MUTED));
                }
            });
            ui.add_space(4.0);
            let total_h = ui.available_height();
            if let Some(v) = &snap.view {
                let chart_h = (total_h * 0.6).max(180.0);
                draw_chart(ui, v, chart_h);
                ui.add_space(6.0);
                ui.label(egui::RichText::new("LIQUIDITY HEATMAP · bids teal · asks orange").size(11.0).strong().color(MUTED));
                let heat_h = (total_h - chart_h - 30.0).max(140.0);
                draw_heatmap(ui, v, heat_h);
            } else {
                ui.centered_and_justified(|ui| {
                    ui.label(egui::RichText::new("Waiting for the Pulse server…\nStart the Python hub, then this window fills with live data.").color(MUTED));
                });
            }
        });
    }
}

#[cfg(not(target_os = "android"))]
pub fn run() -> eframe::Result<()> {
    let url = std::env::var("PULSE_WS_URL").unwrap_or_else(|_| "ws://127.0.0.1:3000/ws".to_string());
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default().with_inner_size([1280.0, 820.0]).with_min_inner_size([820.0, 560.0]),
        ..Default::default()
    };
    eframe::run_native("Pulse · XAUUSD & BTCUSD", options, Box::new(move |cc| Ok(Box::new(PulseApp::new(cc, url)))))
}

#[cfg(target_os = "android")]
#[no_mangle]
pub fn android_main(app: winit::platform::android::activity::AndroidApp) {
    use winit::platform::android::EventLoopBuilderExtAndroid;
    let url = std::env::var("PULSE_WS_URL").unwrap_or_else(|_| "ws://127.0.0.1:3000/ws".to_string());
    let options = eframe::NativeOptions {
        event_loop_builder: Some(Box::new(move |builder| {
            builder.with_android_app(app.clone());
        })),
        ..Default::default()
    };
    let _ = eframe::run_native("Pulse · XAUUSD & BTCUSD", options, Box::new(move |cc| Ok(Box::new(PulseApp::new(cc, url)))));
}
