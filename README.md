# yolo

An automated trading bot that runs the YOLO strategy on Hyperliquid, sized from RobotWealth weights. See `CLAUDE.md` for architecture and configuration.

## Daily run

`uv run yolo run` runs a full rebalance. A second run on the same day exits without doing anything unless you pass `--force`. `uv run yolo run --dry-run` logs the orders it would place and sends and cancels nothing.

Choose the weights source with `WEIGHT_SOURCE=sheet` (default) or `WEIGHT_SOURCE=api` in `.env`, or per run with `--source sheet|api`. Preview targets without trading using `uv run yolo trades --source api`.

## Validating the API source against the sheet (shadow mode)

Before switching `WEIGHT_SOURCE` to `api`, run both sources side by side for several days. The sheet stays the live source while the API's targets are compared with it and logged.

1. Add `SHADOW_COMPARE=1` to `.env`. From then on `yolo run` computes the API source's trade targets from the same live positions and balance, compares them with the sheet's, writes the result, and then trades from the sheet as usual. A failure in the comparison is logged and never stops the live run.
2. To compare without trading at all, run `uv run yolo shadow`. Add `--no-record` to print the table without saving it.
3. Check progress with `uv run yolo shadow-status`. It shows the recent days and says READY once the sources have agreed on `SHADOW_REQUIRED_DAYS` (default 5) consecutive calendar days. A missing or disagreeing day resets the count.
4. When it says READY, set `WEIGHT_SOURCE=api`. Nothing forces this, the status is advice.

What gets written:

- `data/yolo_shadow_<date>.csv` has one row per coin with price, position and trade value from both sources, the dollar difference, the reason for any disagreement, and the API's `vol`, `combo`, `uct_weight` and `vst_weight`. If a coin disagrees, find the first column where the two sides diverge: price and position first, then weights, then the trade.
- `data/shadow_log.csv` has one row per date. Rerunning on the same day replaces that day's row.

A coin agrees if both sources are under `MIN_TRADE_USD`, or their trade values are within `SHADOW_TOLERANCE_USD` (default 25), or they are on the same side and within `SHADOW_TOLERANCE_PCT` (default 0.10) of the larger trade. A day agrees only if every coin does. Possible reasons for a disagreement are `opposite sides`, `only api trades`, `only sheet trades`, `size differs` and `missing from sheet` / `missing from api`.

## Safety settings

`MAX_TRADE_USD` and `MAX_TOTAL_USD` abort a run if one order, or the run's total order value, would exceed them (0 disables). On any failure the bot cancels only its own resting orders. See the "Runtime safety" section of `CLAUDE.md`.
