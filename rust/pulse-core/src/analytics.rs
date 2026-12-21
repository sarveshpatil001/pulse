//! Local indicator math. Mirrors the Python engine so the Rust UI can draw
//! and cross-check numbers without waiting for the next snapshot.

use crate::Candle;

pub fn sma(values: &[f64], period: usize) -> Vec<Option<f64>> {
    let mut out = vec![None; values.len()];
    if period == 0 {
        return out;
    }
    let mut running = 0.0;
    for (i, value) in values.iter().enumerate() {
        running += *value;
        if i >= period {
            running -= values[i - period];
        }
        if i + 1 >= period {
            out[i] = Some(running / period as f64);
        }
    }
    out
}

pub fn ema(values: &[f64], period: usize) -> Vec<Option<f64>> {
    let mut out = vec![None; values.len()];
    if period == 0 || values.len() < period {
        return out;
    }
    let k = 2.0 / (period as f64 + 1.0);
    let mut prev = values[..period].iter().sum::<f64>() / period as f64;
    out[period - 1] = Some(prev);
    for i in period..values.len() {
        prev = values[i] * k + prev * (1.0 - k);
        out[i] = Some(prev);
    }
    out
}

/// Wilder's RSI. Returns a series aligned with `closes`.
pub fn rsi(closes: &[f64], period: usize) -> Vec<Option<f64>> {
    let mut out = vec![None; closes.len()];
    if period == 0 || closes.len() <= period {
        return out;
    }
    let mut gains = 0.0;
    let mut losses = 0.0;
    for i in 1..=period {
        let change = closes[i] - closes[i - 1];
        gains += change.max(0.0);
        losses += (-change).max(0.0);
    }
    let mut avg_gain = gains / period as f64;
    let mut avg_loss = losses / period as f64;
    out[period] = Some(rsi_value(avg_gain, avg_loss));
    for i in period + 1..closes.len() {
        let change = closes[i] - closes[i - 1];
        avg_gain = (avg_gain * (period as f64 - 1.0) + change.max(0.0)) / period as f64;
        avg_loss = (avg_loss * (period as f64 - 1.0) + (-change).max(0.0)) / period as f64;
        out[i] = Some(rsi_value(avg_gain, avg_loss));
    }
    out
}

fn rsi_value(avg_gain: f64, avg_loss: f64) -> f64 {
    if avg_loss == 0.0 {
        if avg_gain > 0.0 {
            100.0
        } else {
            50.0
        }
    } else {
        let rs = avg_gain / avg_loss;
        100.0 - 100.0 / (1.0 + rs)
    }
}

/// Running VWAP from the first candle, same formula as the Python engine.
pub fn vwap(candles: &[Candle]) -> Option<f64> {
    let mut pv = 0.0;
    let mut vol = 0.0;
    for c in candles {
        let typical = (c.high + c.low + c.close) / 3.0;
        let v = if c.volume > 0.0 { c.volume } else { 1e-9 };
        pv += typical * v;
        vol += v;
    }
    if vol > 0.0 {
        Some(pv / vol)
    } else {
        None
    }
}

/// Bid vs ask pressure near the mid price, in [-1, 1]. Mirrors `OrderBook.imbalance`.
pub fn imbalance(bids: &[(f64, f64)], asks: &[(f64, f64)], band_pct: f64) -> f64 {
    let best_bid = bids.first().map(|l| l.0);
    let best_ask = asks.first().map(|l| l.0);
    let mid = match (best_bid, best_ask) {
        (Some(b), Some(a)) => (b + a) / 2.0,
        (Some(b), None) => b,
        (None, Some(a)) => a,
        (None, None) => return 0.0,
    };
    if mid <= 0.0 {
        return 0.0;
    }
    let band = mid * band_pct;
    let mut bid_vol: f64 = bids
        .iter()
        .take(15)
        .filter(|(price, _)| (mid - price).abs() <= band)
        .map(|(_, size)| size)
        .sum();
    let mut ask_vol: f64 = asks
        .iter()
        .take(15)
        .filter(|(price, _)| (price - mid).abs() <= band)
        .map(|(_, size)| size)
        .sum();
    if bid_vol + ask_vol <= 0.0 {
        bid_vol = bids.iter().take(15).map(|(_, size)| size).sum();
        ask_vol = asks.iter().take(15).map(|(_, size)| size).sum();
    }
    let total = bid_vol + ask_vol;
    if total <= 0.0 {
        0.0
    } else {
        (bid_vol - ask_vol) / total
    }
}

pub fn last_some(series: &[Option<f64>]) -> Option<f64> {
    series.iter().rev().find_map(|v| *v)
}

pub fn change_pct(candles: &[Candle]) -> f64 {
    match (candles.first(), candles.last()) {
        (Some(first), Some(last)) if first.close != 0.0 => (last.close - first.close) / first.close * 100.0,
        _ => 0.0,
    }
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct LocalIndicators {
    pub vwap: Option<f64>,
    pub ema20: Option<f64>,
    pub ema50: Option<f64>,
    pub rsi14: Option<f64>,
    pub change_pct: f64,
}

pub fn local_indicators(candles: &[Candle]) -> LocalIndicators {
    let closes: Vec<f64> = candles.iter().map(|c| c.close).collect();
    LocalIndicators {
        vwap: vwap(candles),
        ema20: last_some(&ema(&closes, 20)),
        ema50: last_some(&ema(&closes, 50)),
        rsi14: last_some(&rsi(&closes, 14)),
        change_pct: change_pct(candles),
    }
}

/// A price alert rule that lives on the client. Same crossing rule as the Python hub.
pub fn alert_crossed(direction: &str, rule_price: f64, price: f64) -> bool {
    match direction {
        "above" => price >= rule_price,
        "below" => price <= rule_price,
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn candles(closes: &[f64]) -> Vec<Candle> {
        closes
            .iter()
            .enumerate()
            .map(|(i, c)| Candle {
                time: i as i64 * 60_000,
                open: c - 1.0,
                high: c + 1.5,
                low: c - 1.5,
                close: *c,
                volume: 10.0 + i as f64,
            })
            .collect()
    }

    #[test]
    fn sma_and_ema_match_python() {
        let values = [1.0, 2.0, 3.0, 4.0, 5.0];
        assert_eq!(sma(&values, 3), vec![None, None, Some(2.0), Some(3.0), Some(4.0)]);
        let e = ema(&values, 3);
        assert_eq!(e[0], None);
        assert!((e[2].unwrap() - 2.0).abs() < 1e-12);
        assert!((e[3].unwrap() - 3.0).abs() < 1e-12);
        assert!((e[4].unwrap() - 4.0).abs() < 1e-12);
    }

    #[test]
    fn rsi_edges() {
        let up: Vec<f64> = (1..40).map(|v| v as f64).collect();
        assert!((rsi(&up, 14).last().unwrap().unwrap() - 100.0).abs() < 1e-9);
        let down: Vec<f64> = (1..40).rev().map(|v| v as f64).collect();
        assert!(rsi(&down, 14).last().unwrap().unwrap().abs() < 1e-9);
        // Wilder's textbook example, first RSI value ~70.46
        let closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28];
        let value = rsi(&closes, 14)[14].unwrap();
        assert!((value - 70.46).abs() < 0.1, "rsi was {value}");
    }

    #[test]
    fn vwap_and_local_indicators() {
        let data = candles(&[100.0, 102.0, 101.0, 104.0, 103.0, 106.0]);
        let v = vwap(&data).unwrap();
        assert!(v > 100.0 && v < 106.0);
        let local = local_indicators(&data);
        assert!(local.vwap.is_some());
        assert!(local.ema20.is_none()); // fewer than 20 candles
        assert!(local.change_pct > 0.0);
        assert!(vwap(&[]).is_none());
    }

    #[test]
    fn imbalance_matches_engine_behaviour() {
        let bids = vec![(99.0, 10.0), (98.0, 5.0), (97.0, 5.0)];
        let asks = vec![(101.0, 2.0), (102.0, 1.0)];
        // band = 2% of mid (100) = 2.0: bids 99, 98 (15 total); asks 101, 102 (3 total)
        let value = imbalance(&bids, &asks, 0.02);
        assert!((value - 12.0 / 18.0).abs() < 1e-9, "was {value}");
        assert_eq!(imbalance(&[], &[], 0.004), 0.0);
        let all_bids = imbalance(&[(100.0, 5.0)], &[(100.5, 0.5)], 0.0001);
        assert!(all_bids > 0.0);
    }

    #[test]
    fn alert_crossing() {
        assert!(alert_crossed("above", 100.0, 100.0));
        assert!(!alert_crossed("above", 100.0, 99.9));
        assert!(alert_crossed("below", 100.0, 99.0));
        assert!(!alert_crossed("auto", 100.0, 200.0));
    }
}
