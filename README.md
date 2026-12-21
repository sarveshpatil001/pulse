# Pulse — live market desk for XAUUSD and BTCUSD

Pulse is a trading analysis app built in **Python and Rust only**.

- **Python** is the engine: live feeds, indicators, order flow, liquidity heatmap, whale flow, AI bias, alerts and voice command parsing.
- **Rust** is the client: a desktop app (egui) and a terminal client that connect to the Python hub over WebSocket and draw the data at full speed.
- The Python hub also serves a mobile-friendly dashboard page. That page is the quickest way to use the app on **Android and desktop today** (open it in the browser, use "Add to home screen" on Android).

Demo data is simulated. Do not trade on demo data. This is analysis software, not financial advice.

![Pulse dashboard with demo data](docs/screenshot-python.png)

---

## What it does

| Feature | Where | Notes |
|---|---|---|
| Live BTCUSD feed | `python/pulse/feeds/delta.py` | Delta Exchange public REST + WebSocket (`trades`, `ob_updates`). No key needed. Contract sizes are converted to BTC (1 contract = 0.001 BTC). |
| Live XAUUSD feed | `python/pulse/feeds/mt5.py` | MetaTrader 5 bridge (ticks, candles, Market Depth). Windows only, needs a running MT5 terminal. |
| Demo feed | `python/pulse/feeds/demo.py` | Random-walk market with trades, order book, walls and whale prints. Lets you run everything offline. |
| Trades → candles | `python/pulse/hub.py` | Builds 1m, 5m, 15m, 1h, 4h candles from the trade tape. |
| Indicators | `python/pulse/indicators.py` | SMA, EMA (20/50/200), RSI (Wilder), MACD, Bollinger Bands, ATR, Stochastic, VWAP. |
| Order flow | `python/pulse/orderflow.py` | Buy/sell delta per candle, cumulative delta, buy ratio, large prints. |
| Liquidity heatmap | `python/pulse/heatmap.py` | Price × time grid of resting liquidity, plus wall detection (orders much bigger than normal). |
| Whale flow | `python/pulse/whales.py` | Large prints on the tape (USD threshold per symbol) + optional on-chain transfers via Whale Alert. |
| AI bias engine | `python/pulse/signals.py` | Rule-based score from -100 to +100 with a reason list: trend, RSI, MACD, VWAP, order book imbalance, order flow, heatmap walls, whale flow. |
| AI summary | `python/pulse/ai.py` | Template text from engine numbers. If `PULSE_LLM_API_KEY` is set, an OpenAI-compatible LLM rewrites the same facts in plain words. The LLM never adds numbers. |
| Voice commands | `python/pulse/voice.py` | Parser for "show gold", "switch to 5 minutes", "set alert at 65000 above", "what is the bias", "analyze bitcoin", "read whales", "read the heatmap", "read order book", "help", … |
| Speech in/out | browser Web Speech API (dashboard); optional Whisper + Piper (server) | The dashboard listens with the browser microphone and speaks replies. The server has `/api/voice/transcribe` (faster-whisper) and `/api/voice/speak` (Piper) endpoints for offline speech. |
| Alerts | hub + clients | Price cross alerts (set by voice/text/UI), whale print alerts, bias flip alerts. Spoken and shown as toasts. |
| Rust desktop app | `rust/pulse-app` | egui window: candles chart with VWAP/EMA/RSI, liquidity heatmap, order book, whale prints, AI bias card, alerts, command box. |
| Rust terminal client | `rust/pulse-cli` | Prints live snapshots, alerts and command replies. |

---

## Quick start (Python hub + dashboard)

```bash
cd trading-app/python
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PULSE_PORT=3000 PULSE_DEMO_SPEED=3 .venv/bin/python -m pulse.server
```

Open `http://localhost:3000/`. By default both symbols use the demo feed.

What you get on the page:

- TradingView-style candle chart with volume, EMA 20/50, Bollinger Bands, VWAP, crosshair OHLC readout and indicator stats (RSI, MACD, ATR, Stochastic).
- Order flow panel: delta bars and cumulative delta line.
- Liquidity heatmap with wall markers.
- Order book ladder with imbalance bar, whale flow list, AI bias card, alerts.
- Voice button (browser speech recognition), spoken replies (browser speech synthesis), text command box, quick command chips.
- Mobile-responsive layout.

## Live data modes

Settings are environment variables (see `python/.env.example`).

| Goal | Environment |
|---|---|
| Delta Exchange live BTCUSD | `PULSE_FEED=delta` (or `PULSE_BTC_FEED=delta`, `PULSE_XAU_FEED=demo`) |
| Delta testnet | add `PULSE_DELTA_TESTNET=1` |
| MT5 live XAUUSD (Windows PC or VPS) | `PULSE_FEED=mt5` (or `PULSE_XAU_FEED=mt5`), then `pip install MetaTrader5` on the Windows machine and log in to MT5 first |
| Mixed | `PULSE_BTC_FEED=delta PULSE_XAU_FEED=mt5` |
| LLM analysis | `PULSE_LLM_API_KEY=...` (optional `PULSE_LLM_BASE_URL`, `PULSE_LLM_MODEL`) |
| On-chain whales | `WHALE_ALERT_API_KEY=...` (paid) |
| Server speech | `pip install faster-whisper` for speech-to-text; install the `piper` binary and set `PULSE_PIPER_MODEL` for speech output |

If MT5 is requested on a machine without the package, the hub falls back to demo data for that symbol and says so in `/api/health` and the UI.

MT5 notes: the `MetaTrader5` Python package works only on Windows, next to a logged-in MT5 terminal. It has no tick callback (the bridge polls) and no built-in indicators (Pulse computes its own).

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Feeds in use, notes, LLM/voice availability |
| `GET /api/meta` | Symbols, resolutions, voice/LLM flags |
| `GET /api/snapshot?symbol=BTCUSD&resolution=5m` | Full view: candles, indicators, flow, order book, heatmap, whales, signal |
| `POST /api/command` `{"text": "...", "symbol": "...", "resolution": "..."}` | Voice/text command → reply text + UI action |
| `POST /api/ai/summary?symbol=XAUUSD` | Full AI written analysis |
| `GET/POST /api/alerts`, `DELETE /api/alerts/{id}` | List, add, cancel price alerts |
| `POST /api/voice/transcribe` (audio file) | Speech → text (needs `faster-whisper`, else 501) |
| `POST /api/voice/speak` `{"text": "..."}` | Text → WAV (needs `piper` + `PULSE_PIPER_MODEL`, else 501) |
| `WS /ws` | Live stream: `hello`, `view` (full snapshot each second), `tick` (throttled), `alert`, `command_result`, `ai_summary`. Send `subscribe`, `command`, `ai_summary` |

## Rust clients

```bash
cd trading-app/rust
cargo test -p pulse-core                 # wire parsing + local analytics tests
cargo run -p pulse-cli -- --views 3      # 3 live snapshots from ws://127.0.0.1:3000/ws
cargo run -p pulse-cli -- --symbol XAUUSD --resolution 15m
cargo run -p pulse-cli -- --command "what is the bias"
cargo run -p pulse-app                   # desktop window (needs a display)
```

- `pulse-core`: wire types and message parsing, plus local analytics that mirror the Python engine (SMA, EMA, RSI, VWAP, order book imbalance, alert crossing). Tests include a full sample `view` message captured from the hub.
- `pulse-cli`: terminal client; prints price, bias, RSI, delta, local VWAP, imbalance, whale count; forwards alerts and commands.
- `pulse-app`: egui desktop UI. Set `PULSE_WS_URL` to point at another hub (default `ws://127.0.0.1:3000/ws`). Client-side price alerts are checked on every tick.
- **Android:** the UI is plain Rust/egui, which supports Android targets, but this workspace has no Android SDK/NDK, so an APK was not built here. Until a native Android build is added, use the dashboard in the Android browser (it is a responsive web app and can be installed to the home screen).

## Project layout

```
trading-app/
  README.md
  python/
    pulse/
      config.py        settings from environment
      models.py        Candle, Trade, OrderBook
      indicators.py    indicator math
      orderflow.py     delta / cumulative delta / large prints
      heatmap.py       liquidity grid + walls
      whales.py        whale tracker + optional on-chain transfers
      signals.py       rule-based AI bias engine
      ai.py            template / LLM summary
      voice.py         command parser + optional Whisper/Piper
      hub.py           live state, views, alerts, command handling
      server.py        FastAPI REST + WebSocket + static dashboard
      feeds/           demo.py, delta.py, mt5.py
      static/index.html dashboard
    tests/             pytest suite (26 tests)
    requirements.txt, pyproject.toml, run.sh, .env.example
  rust/
    pulse-core/        shared types + analytics
    pulse-cli/         terminal client
    pulse-app/         egui desktop app
```

## Verification status

What was run and seen on 2026-12-21 in the Linux build workspace:

- **Python tests:** `pytest` → 26 passed (indicators, order flow, heatmap, voice parser, whale tracker, hub views + alerts + commands, AI template, Delta payload parsing, REST + WebSocket server).
- **Delta Exchange:** `history/candles` returned live 5m bars; a 12-second socket session received 48 live trades and 81 order book updates from the India production endpoints, with 60 levels per side.
- **MT5 adapter:** code is complete but was not run. The `MetaTrader5` package and terminal are Windows-only and not present in this Linux workspace. On a machine without it the hub falls back to demo data for that symbol.
- **Dashboard:** opened in the browser at the preview URL. Live price, bias card with reasons, order book rows, whale prints, heatmap walls, stats and alerts all updated from the demo feed. No console errors after adding the favicon. Voice input/output uses the browser Speech APIs, which were not exercised with a microphone here.
- **Rust:** `cargo test -p pulse-core -p pulse-cli` → 8 passed. `cargo build -p pulse-app` → finished without warnings. `pulse-cli` was run against the live Python hub: it printed live views and handled commands (`what is the bias`, `read whales`, XAUUSD 15m). The `pulse-app` window was compiled but **not opened**, because this workspace has no display.
- **Not run:** Whisper/Piper speech (not installed), LLM summary and Whale Alert on-chain transfers (no keys). They fall back cleanly (template text / HTTP 501 / `available: false`).
- **Android:** no APK was built (no Android SDK/NDK here). Use the dashboard in the Android browser for now.
