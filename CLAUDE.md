# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An automated trading bot that runs the "YOLO" strategy on Hyperliquid (a perps DEX), sized from RobotWealth factor weights (momentum/trend/carry). It rebalances a fixed set of coins to target portfolio weights by placing limit orders through the Hyperliquid Python SDK.

## Commands

- Install deps: `uv sync` (uv.lock is present; pyproject uses `flit_core` as the build backend).
  Requires Python 3.14 (see `.python-version`).
- Console scripts (defined in `pyproject.toml`, installed into `.venv/bin`):
  - `yolo-run` → `yolo.cli:do_yolo` — runs a full rebalance cycle (main entry point).
  - `yolo-pos` → `yolo.cli:update_sheet_positions` — pushes current HL positions/balances to the sheet.
- Most one-off operations (manual orders, reports, history maintenance) are exposed as plain functions in `yolo/cli.py` and invoked by uncommenting a line in the `if __name__ == "__main__":` block at the bottom of that file, e.g. `manual_order()`, `do_reports()`, `recent_fills()`, `update_yolo_history()`.

## Configuration / secrets

Secrets are loaded via `python-dotenv` from a `.env` file (gitignored): `HYPERLIQUID_PK` / `HYPERLIQUID_VAULT` (or the `_TESTNET_` variants), `GOOGLE_CREDENTIALS_FILE`, `SPREADSHEET_ID`, `RW_API_KEY`. Mainnet vs. testnet is a hardcoded `USE_TESTNET` flag in `yolo/hl_utils.py`, not an env var.

## Architecture

Almost all logic lives in the `Yolo` class in `yolo/model.py`, which owns three external connections set up in `__init__`: Hyperliquid (via `yolo/hl_utils.py:setup_hl`), Google Sheets (`google-api-python-client`), and a `requests.Session` for the RobotWealth API.

**Two weight sources coexist mid-refactor** (see recent commit history — "start refactor to get weights from API instead of helper spreadsheet"):

- **Legacy (spreadsheet-driven)**: a Google Sheet referred to as "YTH" (YOLO Trading Helper) has a `Trades` tab with one row per coin (rows 15–24, mapped by `ROW_MAP`). `get_yth_data()` reads target trades/arrival prices from it; `create_orders()`/`create_orders_batch()` place orders sized from those values; `update_yth_positions()`/`update_yth_balances()` write current HL positions/balance back into the sheet. `do_yolo_orders()` loops batches until `more_trades_to_be_done()` is false, then calls `report()`/`report_stats()`, which write CSVs into `data/`.
- **New (API-driven)**: `save_api_data()`/`get_latest_historical()` pull weights/volatilities/historical factor data from `https://api.robotwealth.com/v1/yolo/`, which accumulate into `data_api/history.parquet` via `update_history()`. `build_weights_df()` combines momentum/trend/carry into a vol-scaled target weight per coin and computes the required trade size entirely locally (no sheet involved).

When touching order-sizing or rebalance logic, check which of these two paths is actually in use — `do_yolo()` (the `yolo-run` entry point) currently drives the legacy spreadsheet path.

Other modules:
- `yolo/hl_utils.py` — `setup_hl()` builds the Hyperliquid `Info`/`Exchange` objects from the env vars above and sanity-checks the account has nonzero equity before returning.
- `yolo/hacked_hl.py` — a patched copy of the hyperliquid-python-sdk's `Info`/`Exchange` (`HackedInfo`/`HackedExchange`) with defensive handling for malformed testnet `spot_meta` responses. Only used by `examples/example_utils.py`, not by the main bot.
- `examples/` — a vendored copy of the upstream `hyperliquid-python-sdk` example scripts, kept for reference; not part of the `yolo` package.
- `data/` and `data_api/` — generated/cached CSVs, JSON snapshots, and the accumulated `history.parquet`; treat as output, not source.
- `incidents/` — dated post-mortem notes for production issues (e.g. `zec_loop_2026-07-23`).
- `notes/` — scratch notes and a Nautilus Trader migration sketch (`nautilus.md`); globally gitignored, so don't assume its contents are tracked.

Coins currently traded (from `ROW_MAP` in `yolo/model.py`): ADA, BNB, BTC, DOGE, ETH, HYPE, SOL, TRX, XRP, ZEC.

## Status records

Each run of the trading process produces a set of CSV files (`/data/*.csv`, which track the state of the application per day at various stages:
- `data/yolo_initial_state_*.csv`
- `data/yolo_orders_*.csv`
- `data/yolo_fills_*.csv`
- `data/yolo_summary_*.csv`

these files can be used to track problems and chase bugs. If the application crashes, sometimes they need to be manually created. The `yolo_summary_*.csv` is generated from the earlier files at the end of the process run.  

## Known open issues (`notes/todo.txt`)

- Fix a crash from 2025-11-17.
- Handle the case where the desired trade is above the $10 minimum but rounds to a zero size, producing a repeating no-op loop (related: `incidents/zec_loop_2026-07-23`).

## Style
- lint new code with ruff check - `uvx ruff check --output-format=concise`
- format code with ruff check - `uvx ruff format`
- keep code comments short and concise, no need to over explain every single line
