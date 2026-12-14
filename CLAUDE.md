# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An automated trading bot that runs the "YOLO" strategy on Hyperliquid (a perps DEX), sized from RobotWealth factor weights (momentum/trend/carry). It rebalances a fixed set of coins to target portfolio weights by placing limit orders through the Hyperliquid Python SDK.

## Commands

- Install deps: `uv sync` (uv.lock is present; pyproject uses `flit_core` as the build backend).
  Requires Python 3.14 (see `.python-version`).
- Console scripts (defined in `pyproject.toml`, installed into `.venv/bin`):
  - `yolo <command>` → `yolo.cli:entrypoint` — click CLI (`cli` group in `yolo/cli.py`, config in `ctx.obj`; `main(argv)` returns the exit code for tests); `yolo --help` lists the commands (`run`, `positions`, `trades`, `report`, `stats`, `fills`, `manual-order`, `update-history`, `shadow`, `shadow-status`, ...).
  - `yolo run` flags: `--source sheet|api` (override `WEIGHT_SOURCE`), `--skip COIN` (repeatable, leaves coins untouched), `--dry-run` (send and cancel nothing), `--force` (run even if today's run already completed). Previews without trading: `yolo trades --source api`, `yolo shadow --no-record`.
  - `yolo-run` → `yolo.cli:run` — runs a full rebalance cycle (same as `yolo run`).
  - `yolo-pos` → `yolo.cli:positions` — pushes current HL positions/balances to the sheet.
- Tests: `uv run pytest` (coverage floor is enforced from `pyproject.toml`). Regression tests for past incidents are in `tests/test_regressions.py`; safety behaviour is in `tests/test_safety.py`.

## Configuration / secrets

Secrets are loaded via `python-dotenv` from a `.env` file (gitignored): `HYPERLIQUID_PK` / `HYPERLIQUID_VAULT` (or the `_TESTNET_` variants), `GOOGLE_CREDENTIALS_FILE`, `SPREADSHEET_ID`, `RW_API_KEY`. `example.env` lists every setting with comments; copy it to `.env`. `HYPERLIQUID_VAULT` must be present even if empty (empty means the key's own address). Don't read or print `.env`.

The RobotWealth API only accepts its key as an `api_key` query parameter (no header option), so the key is in every request URL. It is kept out of logs by re-raising request and HTTP errors without the URL (`ApiWeights._fetch`) and by capping the `urllib3` logger at WARNING in `yolo/logging_setup.py`. Keep it that way: never log the URL or `resp.url`, and don't use `raise_for_status()` on API responses.

Non-secret settings come from env vars parsed by `yolo/config.py:Config.from_env()`: `HL_ENV` (`mainnet`|`testnet`), `WEIGHT_SOURCE` (`sheet`|`api`), `DATA_DIR` (a local dir or fsspec URL), `LOG_LEVEL`, `MIN_TRADE_USD`, `MAX_BATCHES`, `GTC_AFTER_BATCHES`, `FILL_WAIT_ATTEMPTS`, `FILL_WAIT_SECONDS`, `TIMEZONE` (the "today" used for state files, default `UTC`), `MAX_ORDER_ERRORS`, `WEIGHTS_REFRESH_ATTEMPTS` (5, old name `SHEET_REFRESH_ATTEMPTS` still read), `WEIGHTS_REFRESH_WAIT_SECONDS` (60), `LOCK_TTL_MINUTES`. Logs go to stdout only.

Strategy parameters (formerly the `mults` dict in `domain.py`) are `Config` fields: `MOMENTUM_MULTIPLIER`, `TREND_MULTIPLIER`, `CARRY_MULTIPLIER` (each 1.0), `TRADE_BUFFER` (0.05) and `MARGIN_REQUIRED` (0.10). The three multipliers must sum to 3.0 or `Config` raises at startup. The multipliers and `TRADE_BUFFER` sizing only affect the API source (`ApiWeights`); the sheet has its own copies, so change both when shadow-comparing. `TRADE_BUFFER` is also the tolerance of the target deviation check on both sources. `MARGIN_REQUIRED` is used only for the margin ratio in the logged exposure summary.

Safety settings (all off/unlimited by default): `DRY_RUN` (or `yolo run --dry-run`) logs the orders without sending or cancelling anything, does one batch, and keeps no run marker; `MAX_TRADE_USD` caps a single order's notional and `MAX_TOTAL_USD` caps the notional of all orders in a run (both abort the run when hit; the total counts every order sent, including cancelled and replaced ones, so leave headroom).

## Shadow mode (validating the API source against the sheet)

Set `SHADOW_COMPARE=1` and `yolo run` (sheet source) first computes the API source's trade targets from the same live positions and balance, compares them to the sheet's, and carries on with the sheet's trades. Any failure in the comparison is logged and never fails the live run. `yolo shadow` does the same comparison standalone (`--no-record` prints only).

- `yolo/shadow.py` writes `data/yolo_shadow_<date>.csv` (per coin: price, position, trade value from both sources, diff, reason, and the API's vol/combo/uct/vst weights for locating where the calculations diverge) and upserts a row in `data/shadow_log.csv`.
- Coins agree if both are under `MIN_TRADE_USD`, or within `SHADOW_TOLERANCE_USD` (25), or on the same side within `SHADOW_TOLERANCE_PCT` (10%) of the larger trade. A day agrees only if every coin does.
- `yolo shadow-status` shows the log and whether `SHADOW_REQUIRED_DAYS` (5) consecutive calendar days agreed, which is the bar for switching `WEIGHT_SOURCE` to `api`.
- Pre-checks in the API path: history rows for the day must be unique per ticker, and positions in coins outside `ROW_MAP` are ignored.

## Runtime safety

- `yolo run` takes a lock (`state/run.lock.json`, best effort, stale after `LOCK_TTL_MINUTES`) and writes `state/completed_<date>.json` on success; a second run the same day exits 0 doing nothing unless `--force`. A failed run writes no marker, and rerunning resumes from live positions.
- Every order carries a client order id starting `0x594f4c4f` ("YOLO"). Only orders with that prefix are cancelled per batch and on failure (exception, max batches, kill-switch, SIGTERM/Ctrl-C); manual or other orders are left alone.
- Errors propagate to a non-zero exit. A coin rejected `MAX_ORDER_ERRORS` times raises; a trade that rounds to zero size is logged and treated as untradeable, and the run stops cleanly once only such trades remain.
- Target deviation check (mirrors the sheet's Q/R/"OK?" columns), run in `create_orders` before any order: for each coin (except `--skip`ped ones) the gap between the target weight and the post-trade weight, as `round((target - w) / target, 2)` (or the absolute gap when the target is 0), must be within `TRADE_BUFFER` (the sheet's `B6`; `TARGET_CHECK=0` disables the check). If any coin is outside it, or the balance or a target weight is unavailable, `TargetCheckFailed` is raised and nothing trades. The target is the sheet's column H (`Vol Scaled Target Weight`) or the API's `vst_weight`, carried in each trade as `target_weight`. The per-coin table is logged.
- HL omits flat coins from `positions()`, so `SheetWeights.update_positions` writes every `ROW_MAP` coin and uses 0 for the missing ones; otherwise the sheet keeps a stale size and the bot re-trades (`incidents/zec_loop_2026-12-09`).
- Waiting for today's weights is shared by both sources (`yolo/freshness.py:wait_until_fresh`, the same two settings). The RW job starts at 09:00 UTC and may be late, crash or need a manual restart: `prepare()` checks freshness (sheet: the last-refresh cell; API: latest date in the history parquet), refreshes (sheet: toggles the refresh cell; API: refetches history, treating request errors and empty payloads as "not yet"), waits `WEIGHTS_REFRESH_WAIT_SECONDS` between attempts and raises `TimeoutError` after `WEIGHTS_REFRESH_ATTEMPTS`. `ensure_update=False` (e.g. `yolo trades`) skips the wait.
- Sheet write failures raise, the sheet refresh wait is capped, and the API source raises on HTTP errors, empty payloads and stale history rather than sizing from old data.

## Architecture

`yolo/factory.py:build_yolo()` wires the real clients and returns a `Yolo` (`yolo/model.py`), which only places orders and orchestrates a run. Its collaborators are injected, so tests use fakes:

- `HLAccount` (`yolo/hl_account.py`) — Hyperliquid address/info/exchange plus positions and balance helpers.
- `WeightSource` (`yolo/weights.py` protocol) — supplies per-coin trades (`prepare`, `sync`, `get_trades`, `more_trades_to_be_done`, `close`). Two implementations, selected by `WEIGHT_SOURCE`:
  - `SheetWeights` (`yolo/sheet.py`): the Google Sheet "YTH" (YOLO Trading Helper) `Trades` tab, one row per coin (rows 15–24, mapped by `ROW_MAP`). `sync()` writes HL positions/balance into the sheet; `get_trades()` reads the targets back.
  - `ApiWeights` (`yolo/api_weights.py`): pulls factor data from `https://api.robotwealth.com/v1/yolo/` into `data_api/history_unrounded.parquet` and computes the vol-scaled target trades locally in `build_weights_df()`.
- `Reporter` (`yolo/reporting.py`) — orders/fills/summary CSVs under `data/`.
- `Store` (`yolo/store.py`) — keyed file storage for those CSV/parquet/JSON files, local or object storage via fsspec.
- `yolo/domain.py` — `ROW_MAP`, `Order`, `OscillationDetected`, `KillSwitchTriggered` and other shared constants.
- `yolo/config.py` — the frozen `Config` dataclass; add new settings here, to `from_env()`, to `example.env` and to this file.
- `yolo/run_guard.py` — `RunGuard`: run lock and per-day completion marker, stored via `Store`.
- `yolo/shadow.py` — sheet-vs-API comparison, shadow report and agreement log.
- `yolo/logging_setup.py` — `configure_logging()`, called once from `cli.main`.

`Yolo.do_yolo_orders()` loops batches until the weight source reports no trades above the minimum, aborting after `MAX_BATCHES`, then writes the reports. Each batch cancels the bot's own resting orders, calls `weights.sync()`, places one limit order per coin with a trade above the minimum, and waits for fills.

## Logging

Right after the Targets table, `create_orders` logs an "Exposure and margin" block (`domain.exposure_summary`, log-only, mirrors the sheet's eight summary cells): pre- and post-trade net and gross USD exposure, margin ratio (`MARGIN_REQUIRED` x gross / balance) and leverage (gross / balance). Position value is `position x arrival_price`; post-trade position is `position + trade`. A failure computing it is logged as a warning and never stops the run.

The run logs its decisions and major steps at INFO to stdout: startup settings, each step, the targets table, a per-coin line saying why it trades or doesn't (minimum, rounded size, price, tif and why, position), rejections, oscillation reversal counts, cancel counts, fill waits, batch n/max, and, on the API path, the per-coin trade-buffer decision and weight scaling. When changing the trading flow, keep logging the decision and its reason, not just the action. Redirect to a file if you want to keep it: `yolo run | tee run.log`.

## Error handling conventions

- No blind `except Exception` (ruff BLE001 is clean for `yolo/`, apart from the vendored `hacked_hl.py`). Catch built-in classes: `API_ERRORS` in `yolo/model.py` is `(OSError, KeyError, ValueError, HyperliquidError)`; network and `requests` errors are `OSError`.
- Project exceptions (`OscillationDetected`, `KillSwitchTriggered`, `TargetCheckFailed`, `RunLocked`, `OrderRejected`) subclass `RuntimeError`. `cli.main` returns 1 for `EXPECTED_FAILURES` (`API_ERRORS`, `RuntimeError`, Google `HttpError`) after logging the traceback; anything else is logged at critical and re-raised, so it still exits non-zero.
- A failure in the live path must raise, never be logged and skipped (the batch no longer swallows errors).
- `do_yolo_orders` catches `BaseException` only to cancel the bot's own orders, then re-raises.

Other modules:
- `yolo/hl_utils.py` — `setup_hl()` builds the Hyperliquid `Info`/`Exchange` objects from the env vars above and sanity-checks the account has nonzero equity before returning.
- `yolo/hacked_hl.py` — a patched copy of the hyperliquid-python-sdk's `Info`/`Exchange` (`HackedInfo`/`HackedExchange`) with defensive handling for malformed testnet `spot_meta` responses. Only used by `examples/example_utils.py`, not by the main bot.
- `examples/` — a vendored copy of the upstream `hyperliquid-python-sdk` example scripts, kept for reference; not part of the `yolo` package.
- `data/`, `data_api/` and `state/` — generated/cached CSVs, JSON snapshots, the accumulated `history_unrounded.parquet`, and the run lock and completion markers; treat as output, not source, and all are gitignored. `state/completed_<date>.json` is a real record that today's run finished: don't delete it to "clean up" (deleting it lets a second run trade again), and don't mistake it for test debris. Tests must write under `tmp_path`, never the project root.
- `incidents/` — dated post-mortem notes for production issues (e.g. `zec_loop_2026-07-23`).
- `notes/` — scratch notes and a Nautilus Trader migration sketch (`nautilus.md`); globally gitignored, so don't assume its contents are tracked.

Coins currently traded (from `ROW_MAP` in `yolo/domain.py`): ADA, BNB, BTC, DOGE, ETH, HYPE, SOL, TRX, XRP, ZEC.

## Status records

Each run of the trading process produces a set of CSV files (`/data/*.csv`, which track the state of the application per day at various stages:
- `data/yolo_initial_state.csv`, `data/yolo_orders.csv`, `data/yolo_fills.csv` and `data/yolo_summary.csv`: one combined file per kind, with a leading `date` column and the day's rows after it (days with no run have no rows; columns that didn't exist on older days are blank). Code reads and writes them through `yolo/daily_files.py` (`read_day`, `write_day`, which replaces that day's rows, `has_day`). `yolo combine-daily` merges the old per-day `data/yolo_<kind>_<date>.csv` files into them (safe to rerun; it skips days already present and leaves the per-day files in place, which nothing reads any more)
- `data/yolo_shadow_*.csv` and `data/shadow_log.csv` (only with shadow mode)

these files can be used to track problems and chase bugs. If the application crashes, sometimes they need to be manually created. The `yolo_summary.csv` rows are generated from the earlier files at the end of the process run.  

## Testing conventions

- Tests use fakes from `tests/conftest.py` (`FakeHLInfo`, `FakeHLExchange`, `FakeSheets`, `FakeWeights`) and the `hl`, `yolo_instance`, `sheet_weights` and `api_weights` fixtures; no test touches the network or a real account.
- `Store(".")` resolves against the current directory, so any test that runs the CLI or writes files must `monkeypatch.chdir(tmp_path)` (or use a `Store(str(tmp_path))`).
- The live wiring in `yolo/factory.py` and `yolo/hl_utils.py` has no tests; it is only exercised by real runs. Check changes there on testnet (`HL_ENV=testnet`) or with `--dry-run`.

## Alerting and deployment

`yolo/alerts.py` posts to `ALERT_WEBHOOK_URL` (empty disables; JSON body with `text` and `content`). `YoloGroup.invoke` alerts when `yolo run` fails (expected or unexpected error, or a non-zero `SystemExit` such as SIGTERM), and `run_command` sends a fills/notional/fees digest after success (`summarise_day`). Posting never raises and never logs the URL (it is a secret). `yolo check-run --by HH:MM` is the dead-man's switch: it alerts and exits 1 if today's completion marker is missing after that time. `GOOGLE_CREDENTIALS_JSON` (the key as a JSON string) takes precedence over `GOOGLE_CREDENTIALS_FILE` (`factory.load_google_credentials`).

The `Dockerfile` is a two-stage build (`uv sync --frozen --no-dev`, non-root user, entrypoint `yolo`, default command `run`; `--build-arg EXTRA_PACKAGES=s3fs` adds an object-store driver). `.github/workflows/ci.yml` runs ruff, mypy, pytest and a docker build. The README has the container, Terraform, scheduling, testnet and runbook sections. `terraform/` deploys the image as a job container on a local Docker host (`kreuzwerker/docker`): the defaults are testnet, `dry_run = true` and `run_on_apply = false`, so applying never trades; secrets are `sensitive` variables that also land in the gitignored state file.

## Project status

The productionisation plan has six phases: 0 stop the bleeding, 1 repair tests, 2 refactor for deployability, 3 runtime safety, 4 shadow-mode validation, 5 cloud packaging and operations. Phases 0–4 are implemented. Phase 5 is implemented except what depends on the cloud provider, which is not chosen: the scheduled mainnet job (retries off, a timeout, plus a `check-run` job), the testnet scheduled job, the platform secret store wiring and the object-store `DATA_DIR`. The README describes the settings those need.

## Known open issues (`notes/todo.txt`)

- Fix a crash from 2025-11-17 (details not recorded anywhere).
- Resolved: a trade above the $10 minimum that rounds to zero size no longer loops (`incidents/zec_loop_2026-07-23`).
- Open until shadow mode has run on real data: whether the API path's weight formula and trade buffer match the sheet's (`notes/rounding.md` items 4 and 6).
- Orders resting from before the cloid prefix existed have no client order id and won't be cancelled automatically.

## Style
- lint new code with ruff check - `uvx ruff check --output-format=concise` (known leftovers: TRY002 in `yolo/hl_utils.py`, BLE001 in the vendored `yolo/hacked_hl.py`)
- format code with ruff format - `uvx ruff format`
- keep code comments short and concise, no need to over explain every single line
