variable "docker_host" {
  description = "Docker daemon address; null uses the provider default (DOCKER_HOST or the local socket). Docker Desktop on macOS may need unix:///Users/<you>/.docker/run/docker.sock."
  type        = string
  default     = null
}

variable "hl_env" {
  description = "Hyperliquid network. Selects the key pair and names the container and volume."
  type        = string
  default     = "testnet"

  validation {
    condition     = contains(["mainnet", "testnet"], var.hl_env)
    error_message = "hl_env must be mainnet or testnet."
  }
}

variable "weight_source" {
  description = "Where trade targets come from."
  type        = string
  default     = "sheet"

  validation {
    condition     = contains(["sheet", "api"], var.weight_source)
    error_message = "weight_source must be sheet or api."
  }
}

variable "dry_run" {
  description = "Log orders without sending any. Keep true until a dry run has been checked."
  type        = bool
  default     = true
}

variable "run_on_apply" {
  description = "Start the job container when applied. When false it is only created, and `docker start -a <name>` runs it."
  type        = bool
  default     = false
}

variable "run_args" {
  description = "Extra arguments for `yolo run`, e.g. [\"--skip\", \"TRX\", \"--skip\", \"XRP\"] to leave coins untouched."
  type        = list(string)
  default     = []
}

variable "image_name" {
  description = "Local image name and tag to build."
  type        = string
  default     = "yolo:local"
}

variable "extra_packages" {
  description = "Extra pip packages baked into the image, e.g. s3fs for an s3:// DATA_DIR."
  type        = string
  default     = ""
}

variable "hyperliquid_pk" {
  description = "Private key for the selected network (HYPERLIQUID_PK or HYPERLIQUID_TESTNET_PK)."
  type        = string
  sensitive   = true
}

variable "hyperliquid_vault" {
  description = "Account address holding the funds, empty if the key is the trading account itself."
  type        = string
  default     = ""
}

variable "spreadsheet_id" {
  description = "YTH spreadsheet id, for the sheet source."
  type        = string
  default     = ""
}

variable "google_credentials_json" {
  description = "Google service account key as a JSON string, for the sheet source."
  type        = string
  default     = ""
  sensitive   = true
}

variable "rw_api_key" {
  description = "RobotWealth API key, for the api source."
  type        = string
  default     = ""
  sensitive   = true
}

variable "alert_webhook_url" {
  description = "Slack or Discord style webhook for failure and summary alerts."
  type        = string
  default     = ""
  sensitive   = true
}

variable "extra_env" {
  description = "Further settings from example.env, e.g. { MAX_TRADE_USD = \"500\", MAX_TOTAL_USD = \"3000\" }."
  type        = map(string)
  default     = {}
}
