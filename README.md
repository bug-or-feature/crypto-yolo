# Crypto YOLO

Crypto YOLO is a momentum, trend & carry trading strategy, from [RW Pro](https://robotwealth.com/rw-pro/). The strategy trades the top 10 crypto coins by market cap; ideal weights are published daily via API, and scripts in this project automate the trades using perpetual futures on [Hyperliquid](https://hyperliquid.xyz/). 

> **NOTE: A RW Pro membership and API key is required to use these scripts**

## Features

- Gets daily weights from the [Yolo Trade Helper Sheet](https://docs.google.com/spreadsheets/d/1fteDLyGoUF1JXae6i9D-Nstka2XMrw4JozJg5iWLKx0/) or direct from the RobotWealth API
- Waits for today's weights to be published, and never sizes from stale data
- Shadow mode to validate the API source against the sheet before switching
- Rebalances ten coins on Hyperliquid mainnet or testnet with batched limit orders until no trades remain
- Dry-run mode and `--skip COIN` to leave coins untouched
- Target deviation check before any order, and a run lock with a per-day completion marker
- Cancels only its own orders, on every batch and on failure or SIGTERM
- Decision logging, including targets, exposure and margin, and daily CSV records of orders, fills and summaries
- Webhook alerts on failure, a daily digest, and a `check-run` dead-man's switch
- Local or S3 state, a Docker image, Terraform for Docker AWS, and CI

## Quickstart

- clone the project to your local machine
- fund your Hyperliquid testnet account, see [here](https://hyperliquid.gitbook.io/hyperliquid-docs/onboarding/testnet-faucet)
- if getting weights from the helper spreadsheet:
  - install with `uv sync --extra sheets`
  - copy `example.env` to `.env`
  - update `.env` with your values for `HYPERLIQUID_TESTNET_PK`, `HYPERLIQUID_TESTNET_VAULT`
  - set up programmatic access to the helper sheet, see [here](https://medium.com/@bopingliu/using-the-google-sheets-api-1f75316d784b)
  - update `.env` with `GOOGLE_CREDENTIALS_FILE` pointing to your credentials file
  - update `.env` with `SPREADSHEET_ID`, the long string in the sheet's URL
- if getting weights direct from the API:
  - install with `uv sync`
  - copy `example.env` to `.env`
  - update `.env` with your value for `RW_API_KEY`. Set `WEIGHT_SOURCE` to `api`
- run `uv run yolo run --skip TRX --skip XRP`. This will do a re-balancing run in dry run mode - it just prints the balancing trades without executing anything. We skip TRX and XRP as they are not set up properly in testnet
- see `.env` comments for other config options

## Daily run

`uv run yolo run` runs a full rebalance. A second run on the same day exits without doing anything unless you pass `--force`. `uv run yolo run --dry-run` logs the orders it would place and sends and cancels nothing.

Choose the weights source with `WEIGHT_SOURCE=sheet` (default) or `WEIGHT_SOURCE=api` in `.env`, or per run with `--source sheet|api`. Preview targets without trading using `uv run yolo trades --source api`.

## Validating the API source against the sheet (shadow mode)

If you are trading with the helper sheet, before switching `WEIGHT_SOURCE` to `api`, run both sources side by side for several days. The sheet stays the live source while the API's targets are compared with it and logged.

1. Add `SHADOW_COMPARE=1` to `.env`. From then on `yolo run` computes the API source's trade targets from the same live positions and balance, compares them with the sheet's, writes the result, and then trades from the sheet as usual. A failure in the comparison is logged and never stops the live run.
2. To compare without trading at all, run `uv run yolo shadow`. Add `--no-record` to print the table without saving it.
3. Check progress with `uv run yolo shadow-status`. It shows the recent days and says READY once the sources have agreed on `SHADOW_REQUIRED_DAYS` (default 5) consecutive calendar days. A missing or disagreeing day resets the count.
4. When it says READY, set `WEIGHT_SOURCE=api`. Nothing forces this, the status is advice.

What gets written:

- `data/yolo_shadow_<date>.csv` has one row per coin with price, position and trade value from both sources, the dollar difference, the reason for any disagreement, and the API's `vol`, `combo`, `uct_weight` and `vst_weight`. If a coin disagrees, find the first column where the two sides diverge: price and position first, then weights, then the trade.
- `data/shadow_log.csv` has one row per date. Rerunning on the same day replaces that day's row.

A coin agrees if both sources are under `MIN_TRADE_USD`, or their trade values are within `SHADOW_TOLERANCE_USD` (default 25), or they are on the same side and within `SHADOW_TOLERANCE_PCT` (default 0.10) of the larger trade. A day agrees only if every coin does. Possible reasons for a disagreement are `opposite sides`, `only api trades`, `only sheet trades`, `size differs` and `missing from sheet` / `missing from api`.

## Running in a container

Build with `docker build -t yolo .`. The image runs as a non-root user with `yolo` as the entrypoint and `run` as the default command, so `docker run --env-file ... yolo` does a full rebalance and `docker run ... yolo trades` runs any other command. To keep state in object storage add the driver at build time, for example `docker build --build-arg EXTRA_PACKAGES=s3fs -t yolo .`, and set `DATA_DIR=s3://bucket/yolo`.

Secrets and settings come from environment variables supplied by the platform's secret store, never baked into the image:

- `HYPERLIQUID_PK` and `HYPERLIQUID_VAULT` (empty string for the key's own address), or the `_TESTNET_` variants with `HL_ENV=testnet`.
- `RW_API_KEY` for the API source, `SPREADSHEET_ID` for the sheet source.
- `GOOGLE_CREDENTIALS_JSON`, the service account key as a JSON string. `GOOGLE_CREDENTIALS_FILE` is only used when this is unset.
- `ALERT_WEBHOOK_URL`, a Slack or Discord style incoming webhook (JSON body with `text` and `content`). Leave it unset to disable alerts.
- `DATA_DIR`, which must be persistent (a mounted volume or an object store URL), because the run lock, the completion marker and the API history live there.

## Deploying with Terraform on Docker

`terraform/docker/` deploys the image as a job container on a Docker host using the `kreuzwerker/docker` provider. It builds the image from the repo `Dockerfile`, creates a persistent volume `yolo-<hl_env>-data` mounted at `/data` (`DATA_DIR`), and creates a container `yolo-<hl_env>` that runs `yolo run`. The container has no restart policy, so each run is started explicitly and the schedule is left to cron or a platform scheduler.

Setup, from the `terraform/docker/` directory:

1. `cp terraform.tfvars.example terraform.tfvars` and fill it in. `terraform.tfvars` and the state files are gitignored.
2. `terraform init`, then `terraform validate`, then `terraform plan` and `terraform apply`.
3. Run the job with `docker start -a yolo-testnet` (or `yolo-mainnet`). Logs are the container's stdout, so `docker logs yolo-testnet` shows them again afterwards.

Variables (all in `variables.tf`):

- `hl_env` (default `testnet`) selects the network, which key pair is used and the container and volume names, so testnet and mainnet are separate deployments with separate locks and completion markers. Use a separate working directory or workspace for each, because they share one state file otherwise.
- `dry_run` (default `true`) sets `DRY_RUN=1`, which logs orders and sends none. Set it to `false` only after a dry run looks right.
- `run_on_apply` (default `false`) starts the container as part of `terraform apply`. Leave it off so applying never trades.
- `run_args` (default empty) is appended to `yolo run`, for example `["--skip", "TRX", "--skip", "XRP"]` to leave those coins untouched, as when testnet lacks them. Changing it replaces the container, so apply and then `docker start -a` as usual. Other flags without their own variable, such as `--force`, go here too. Use `weight_source` rather than `--source`.
- `weight_source`, `spreadsheet_id`, `google_credentials_json`, `rw_api_key`, `alert_webhook_url` map to the settings of the same names in `example.env`. `hyperliquid_pk` and `hyperliquid_vault` become `HYPERLIQUID_PK` and `HYPERLIQUID_VAULT`, or the `_TESTNET_` variants when `hl_env = "testnet"`.
- `extra_env` is a map for any other setting from `example.env`, for example `{ TRADE_BUFFER = "0.05", TIMEZONE = "UTC" }`.
- `extra_packages` adds pip packages to the image, such as `s3fs`, and `docker_host` points at a non-default Docker socket (Docker Desktop on macOS may need `unix:///Users/<you>/.docker/run/docker.sock`).

Notes:

- Secrets are passed to the container as environment variables and are stored in plaintext in `terraform.tfstate`. Keep the state local and out of git, or use a remote backend with encryption.
- The image is rebuilt on `terraform apply` when `Dockerfile`, `pyproject.toml`, `uv.lock` or any `yolo/**/*.py` changes. Changing the image or environment replaces the container but keeps the data volume.
- To rerun a job whose container already exists, use `docker start -a <name>` again. A second run on the same day exits without trading unless the command is changed to include `--force`.
- To go live, set `dry_run = false`, `hl_env = "mainnet"` and apply in a separate mainnet working directory, after testnet runs have passed.
- `terraform destroy` removes the container, image and data volume. The volume holds the completion markers and run history, so back it up first if you need them.

### Copying files to and from the data volume

The volume is mounted at `/data`, which is the `DATA_DIR` root, so the app's keys land at `/data/data/` (reports and the API history, `api-history.parquet`) and `/data/state/` (run lock and completion markers). The app runs as the non-root `yolo` user (uid 10001). The examples use the testnet names, so substitute `yolo-mainnet-data` and the image name from `terraform output image_id` or your `image_name` variable (default `yolo:local`) as needed.

Copy local files into the volume, for example your existing `data/` so the API history and past reports carry over. A throwaway container does the copy as root and then hands ownership to `yolo`, which `docker cp` cannot do (it creates files owned by root, which the app can read but not update):

```
docker run --rm -u 0 --entrypoint sh -v yolo-testnet-data:/data -v "$PWD":/src:ro yolo:local \
  -c 'mkdir -p /data/data && cp -a /src/data/. /data/data/ && chown -R yolo /data'
```

Do not copy `state/` from another environment. A `completed_<today>.json` marker makes the next run exit without trading, and a lock file blocks a run until `LOCK_TTL_MINUTES` passes.

Copy files out of the volume to the host. `docker cp` works on the stopped job container and needs no extra image:

```
docker cp yolo-testnet:/data/data ./testnet-data-backup
docker cp yolo-testnet:/data/state ./testnet-state-backup
```

Look inside the volume, or check a single file:

```
docker run --rm --entrypoint ls -v yolo-testnet-data:/data yolo:local -la /data/data /data/state
docker run --rm --entrypoint cat -v yolo-testnet-data:/data yolo:local /data/data/yolo_summary.csv
```

Remove a stuck run lock (only when no run is active; leave the `completed_<date>.json` markers alone):

```
docker run --rm -u 0 --entrypoint rm -v yolo-testnet-data:/data yolo:local -f /data/state/run.lock.json
```

## Deploying to AWS with Terraform

`terraform/aws/` runs the image as scheduled ECS Fargate tasks in `eu-west-1` (the `region` variable), always with the API weight source. It creates an ECR repository for the image, an S3 bucket used as `DATA_DIR` (`s3://<bucket>/<hl_env>`, so testnet and mainnet are separate), Secrets Manager secrets, a CloudWatch log group `/yolo`, IAM roles, and EventBridge schedules. For each enabled network there is a daily `yolo run` at `schedule_time_utc` (default 09:05 UTC) and a daily `yolo check-run --by <check_by_utc>` (default 09:45 UTC) that alerts if the completion marker is missing. Schedules have retries off. Tasks run in the default VPC with a public IP and no inbound access.

Setup, from the `terraform/aws/` directory, with the AWS CLI logged in to the target account:

1. `cp terraform.tfvars.example terraform.tfvars` and edit it. Only testnet is enabled and `dry_run` is `true` by default.
2. `terraform init`, `terraform validate`, `terraform apply`.
3. Store the secret values with the commands listed by `terraform output set_secret_commands`. They go straight to Secrets Manager and never enter the Terraform state. All of them must be set before a task can start, because ECS cannot start a task whose secret has no value. If you do not use alerts, still set a placeholder URL.
4. Build and push the image with the commands from `terraform output push_image_commands`, run from the repo root. The image is built for `linux/amd64` with `s3fs` installed.
5. Run a job by hand with the command from `terraform output run_task_commands`, and read the log in CloudWatch group `/yolo` (stream prefix `testnet` or `mainnet`). With `dry_run = true` no completion marker is written, so `check-run` will alert each day until you go live.
6. To go live, check a testnet dry run, set `enable_mainnet = true` and `dry_run = false`, and apply. A new image is rolled out by pushing it with a new `image_tag` and applying.

Variables are in `variables.tf`: `region`, `schedule_time_utc`, `check_by_utc`, `enable_testnet`, `enable_mainnet`, `dry_run`, `run_args` (appended to `yolo run`), `image_tag`, `hyperliquid_vault` and `extra_env` (any other setting from `example.env`, applied to every task). The container has no `.env` file, so set the multipliers and other non-default settings in `extra_env`.

Notes:

- ECS has no maximum run time for a task, so the dead-man's switch is the only guard against a hung run. Stop a stuck task with `aws ecs stop-task`, which sends SIGTERM and cancels the bot's own resting orders.
- State is local and gitignored. The state holds no secret values.
- `terraform destroy` fails while the bucket is not empty and keeps secrets for a 7-day recovery window. The bucket holds the completion markers and run history.

## Alerts

With `ALERT_WEBHOOK_URL` set the bot posts to the webhook when `yolo run` fails (any exception, a max-batches abort, or SIGTERM) and a one-line summary of fills, notional and fees after a successful run. A failure to post is logged and never affects the run. The webhook URL is never logged.

A job that never starts cannot report its own failure, so schedule `yolo check-run --by 10:30` as a second job a little after the expected run time. It alerts and exits 1 if today's completion marker is missing, and does nothing if it is earlier than the given time (in `TIMEZONE`).

## Scheduling

Use the platform's cron (Cloud Run Jobs, ECS scheduled task, Fly machine, a Kubernetes CronJob) with these settings:

- Start the `run` job after the RobotWealth job has had time to publish, which starts at 09:00 UTC. The bot waits up to `WEIGHTS_REFRESH_ATTEMPTS` x `WEIGHTS_REFRESH_WAIT_SECONDS` for fresh weights.
- Retries off (max retries 0). A rerun is safe because the completion marker stops a second run the same day, but an automatic retry of a half-finished live run is not something to leave to the scheduler.
- A task timeout longer than the weights wait plus `MAX_BATCHES` x the fill wait, so the platform does not kill it mid-batch. A kill sends SIGTERM, which cancels the bot's own resting orders.
- Alert on a non-zero exit as well, if the platform can, as a backup to the webhook.

## Testnet smoke runs

Run a second scheduled job from the same image with `HL_ENV=testnet`, the `HYPERLIQUID_TESTNET_*` variables and its own `DATA_DIR`, so its lock and marker never touch mainnet's. Run it for every release before promoting the image to the mainnet job.

## Runbook

- Did today's run happen? `yolo check-run --by 00:00` exits 0 only if it completed, and `state/completed_<date>.json` is the record. Do not delete it to rerun, use `--force` instead.
- Rerun after a failure: `yolo run`. It resumes from live positions. A stale run lock expires after `LOCK_TTL_MINUTES`.
- Preview without trading: `yolo run --dry-run`, `yolo trades`.
- Stop trading: disable the schedule. To make a single run send nothing set `DRY_RUN=1`. Open orders the bot placed are cancelled on failure, and manual or older orders without the `0x594f4c4f` client order id prefix are never touched.
- Logs go to stdout. Reports are under `data/` (`yolo_orders.csv`, `yolo_fills.csv`, `yolo_summary.csv`), and `yolo stats --date YYYY-MM-DD` regenerates a day's summary.
- Rollback: redeploy the previous image tag. State is in `DATA_DIR`, not in the image.

## CI

`.github/workflows/ci.yml` runs ruff check and format, mypy, pytest with the coverage floor, and a docker build on every pull request. Nothing in CI trades.

## Safety settings

On any failure the bot cancels only its own resting orders. See the "Runtime safety" section of `AGENTS.md`.
