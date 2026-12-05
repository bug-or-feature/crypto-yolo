# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An automated trading bot that runs the "YOLO" strategy on Hyperliquid (a perps DEX), sized from RobotWealth factor weights (momentum/trend/carry). It rebalances a fixed set of coins to target portfolio weights by placing limit orders through the Hyperliquid Python SDK.

## Commands

- Install deps: `uv sync` (uv.lock is present; pyproject uses `flit_core` as the build backend).
  Requires Python 3.14 (see `.python-version`).
- Console scripts (defined in `pyproject.toml`, installed into `.venv/bin`):
  - `yolo <command>` → `yolo.cli:main` — argparse CLI; `yolo --help` lists the commands (`run`, `positions`, `trades`, `report`, `stats`, `fills`, `manual-order`, `update-history`, `compare`, ...).
  - `yolo-run` → `yolo.cli:run` — runs a full rebalance cycle (same as `yolo run`).
  - `yolo-pos` → `yolo.cli:positions` — pushes current HL positions/balances to the sheet.
- Tests: `uv run pytest` (coverage floor is enforced from `pyproject.toml`). Regression tests for past incidents are in `tests/test_regressions.py`; safety behaviour is in `tests/test_safety.py`.

## Configuration / secrets

Secrets are loaded via `python-dotenv` from a `.env` file (gitignored): `HYPERLIQUID_PK` / `HYPERLIQUID_VAULT` (or the `_TESTNET_` variants), `GOOGLE_CREDENTIALS_FILE`, `SPREADSHEET_ID`, `RW_API_KEY`.

Non-secret settings come from env vars parsed by `yolo/config.py:Config.from_env()`: `HL_ENV` (`mainnet`|`testnet`), `WEIGHT_SOURCE` (`sheet`|`api`), `DATA_DIR` (a local dir or fsspec URL), `LOG_LEVEL`, `MIN_TRADE_USD`, `MAX_BATCHES`, `GTC_AFTER_BATCHES`, `FILL_WAIT_ATTEMPTS`, `FILL_WAIT_SECONDS`, `TIMEZONE` (the "today" used for state files, default `UTC`), `MAX_ORDER_ERRORS`, `SHEET_REFRESH_ATTEMPTS`, `LOCK_TTL_MINUTES`. Logs go to stdout only.

Safety settings (all off/unlimited by default): `DRY_RUN` (or `yolo run --dry-run`) logs the orders without sending or cancelling anything, does one batch, and keeps no run marker; `MAX_TRADE_USD` caps a single order's notional and `MAX_TOTAL_USD` caps the notional of all orders in a run (both abort the run when hit; the total counts every order sent, including cancelled and replaced ones, so leave headroom).

## Runtime safety

- `yolo run` takes a lock (`state/run.lock.json`, best effort, stale after `LOCK_TTL_MINUTES`) and writes `state/completed_<date>.json` on success; a second run the same day exits 0 doing nothing unless `--force`. A failed run writes no marker, and rerunning resumes from live positions.
- Every order carries a client order id starting `0x594f4c4f` ("YOLO"). Only orders with that prefix are cancelled per batch and on failure (exception, max batches, kill-switch, SIGTERM/Ctrl-C); manual or other orders are left alone.
- Errors propagate to a non-zero exit. A coin rejected `MAX_ORDER_ERRORS` times raises; a trade that rounds to zero size is logged and treated as untradeable, and the run stops cleanly once only such trades remain.
- Sheet write failures raise, the sheet refresh wait is capped, and the API source raises on HTTP errors, empty payloads and stale history rather than sizing from old data.

## Architecture

`yolo/factory.py:build_yolo()` wires the real clients and returns a `Yolo` (`yolo/model.py`), which only places orders and orchestrates a run. Its collaborators are injected, so tests use fakes:

- `HLAccount` (`yolo/hl_account.py`) — Hyperliquid address/info/exchange plus positions and balance helpers.
- `WeightSource` (`yolo/weights.py` protocol) — supplies per-coin trades (`prepare`, `sync`, `get_trades`, `more_trades_to_be_done`, `close`). Two implementations, selected by `WEIGHT_SOURCE`:
  - `SheetWeights` (`yolo/sheet.py`): the Google Sheet "YTH" (YOLO Trading Helper) `Trades` tab, one row per coin (rows 15–24, mapped by `ROW_MAP`). `sync()` writes HL positions/balance into the sheet; `get_trades()` reads the targets back.
  - `ApiWeights` (`yolo/api_weights.py`): pulls factor data from `https://api.robotwealth.com/v1/yolo/` into `data_api/history_unrounded.parquet` and computes the vol-scaled target trades locally in `build_weights_df()`.
- `Reporter` (`yolo/reporting.py`) — orders/fills/summary CSVs under `data/`.
- `Store` (`yolo/store.py`) — keyed file storage for those CSV/parquet/JSON files, local or object storage via fsspec.
- `yolo/domain.py` — `ROW_MAP`, `Order`, `OscillationDetected` and other shared constants.

`Yolo.do_yolo_orders()` loops batches until the weight source reports no trades above the minimum, aborting after `MAX_BATCHES`, then writes the reports.

Other modules:
- `yolo/hl_utils.py` — `setup_hl()` builds the Hyperliquid `Info`/`Exchange` objects from the env vars above and sanity-checks the account has nonzero equity before returning.
- `yolo/hacked_hl.py` — a patched copy of the hyperliquid-python-sdk's `Info`/`Exchange` (`HackedInfo`/`HackedExchange`) with defensive handling for malformed testnet `spot_meta` responses. Only used by `examples/example_utils.py`, not by the main bot.
- `examples/` — a vendored copy of the upstream `hyperliquid-python-sdk` example scripts, kept for reference; not part of the `yolo` package.
- `data/` and `data_api/` — generated/cached CSVs, JSON snapshots, and the accumulated `history_unrounded.parquet`; treat as output, not source.
- `incidents/` — dated post-mortem notes for production issues (e.g. `zec_loop_2026-07-23`).
- `notes/` — scratch notes and a Nautilus Trader migration sketch (`nautilus.md`); globally gitignored, so don't assume its contents are tracked.

Coins currently traded (from `ROW_MAP` in `yolo/domain.py`): ADA, BNB, BTC, DOGE, ETH, HYPE, SOL, TRX, XRP, ZEC.

## Status records

Each run of the trading process produces a set of CSV files (`/data/*.csv`, which track the state of the application per day at various stages:
- `data/yolo_initial_state_*.csv`
- `data/yolo_orders_*.csv`
- `data/yolo_fills_*.csv`
- `data/yolo_summary_*.csv`

these files can be used to track problems and chase bugs. If the application crashes, sometimes they need to be manually created. The `yolo_summary_*.csv` is generated from the earlier files at the end of the process run.  

## Known open issues (`notes/todo.txt`)

- Fix a crash from 2025-11-17.
- (Fixed in Phase 3) a trade above the $10 minimum that rounds to zero size no longer loops; see `incidents/zec_loop_2026-07-23`.

## Style
- lint new code with ruff check - `uvx ruff check --output-format=concise`
- format code with ruff check - `uvx ruff format`
- keep code comments short and concise, no need to over explain every single line
