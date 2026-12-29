locals {
  testnet   = var.hl_env == "testnet"
  name      = "yolo-${var.hl_env}"
  data_path = "/data"
  repo_root = abspath("${path.module}/../..")

  # settings left empty are omitted so the app defaults apply; the vault must always be present
  optional_env = {
    SPREADSHEET_ID          = var.spreadsheet_id
    GOOGLE_CREDENTIALS_JSON = var.google_credentials_json
    RW_API_KEY              = var.rw_api_key
    ALERT_WEBHOOK_URL       = var.alert_webhook_url
  }

  env = merge(
    {
      HL_ENV        = var.hl_env
      WEIGHT_SOURCE = var.weight_source
      DATA_DIR      = local.data_path
      DRY_RUN       = var.dry_run ? "1" : "0"
      (local.testnet ? "HYPERLIQUID_TESTNET_PK" : "HYPERLIQUID_PK")       = var.hyperliquid_pk
      (local.testnet ? "HYPERLIQUID_TESTNET_VAULT" : "HYPERLIQUID_VAULT") = var.hyperliquid_vault
    },
    { for k, v in local.optional_env : k => v if nonsensitive(v != "") },
    var.extra_env,
  )

  # rebuild when anything that goes into the image changes
  build_inputs = concat(
    ["Dockerfile", "pyproject.toml", "uv.lock", "README.md"],
    tolist(fileset(local.repo_root, "yolo/**/*.py")),
  )
}

resource "docker_image" "yolo" {
  name         = var.image_name
  keep_locally = true

  build {
    context    = local.repo_root
    dockerfile = "Dockerfile"
    build_args = { EXTRA_PACKAGES = var.extra_packages }
  }

  triggers = {
    sources = sha1(join("", [for f in local.build_inputs : filesha1("${local.repo_root}/${f}")]))
    extra   = var.extra_packages
  }
}

# run lock, completion markers, reports and API history; survives container replacement
resource "docker_volume" "data" {
  name = "${local.name}-data"
}

resource "docker_container" "yolo" {
  name  = local.name
  image = docker_image.yolo.image_id

  command = concat(["run"], var.run_args)
  env     = [for k, v in local.env : "${k}=${v}"]

  # a once-a-day job: never restarted by the daemon, and not kept running by Terraform
  restart      = "no"
  must_run     = false
  start        = var.run_on_apply
  rm           = false
  stop_signal  = "SIGTERM"
  stop_timeout = 60

  volumes {
    volume_name    = docker_volume.data.name
    container_path = local.data_path
  }

  labels {
    label = "app"
    value = "yolo"
  }
  labels {
    label = "hl_env"
    value = var.hl_env
  }
}
