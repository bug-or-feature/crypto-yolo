variable "region" {
  description = "AWS region."
  type        = string
  default     = "eu-west-1"
}

variable "schedule_time_utc" {
  description = "Daily run time in UTC, HH:MM. The RobotWealth job starts at 09:00 UTC and the app waits for fresh weights."
  type        = string
  default     = "09:05"

  validation {
    condition     = can(regex("^([01][0-9]|2[0-3]):[0-5][0-9]$", var.schedule_time_utc))
    error_message = "schedule_time_utc must be HH:MM."
  }
}

variable "check_by_utc" {
  description = "Time in UTC, HH:MM, at which `yolo check-run` alerts if today's run has not completed."
  type        = string
  default     = "09:45"

  validation {
    condition     = can(regex("^([01][0-9]|2[0-3]):[0-5][0-9]$", var.check_by_utc))
    error_message = "check_by_utc must be HH:MM."
  }
}

variable "enable_testnet" {
  description = "Create the testnet task and schedules."
  type        = bool
  default     = true
}

variable "enable_mainnet" {
  description = "Create the mainnet task and schedules. Leave false until a testnet dry run has been checked."
  type        = bool
  default     = false
}

variable "dry_run" {
  description = "Log orders without sending any. Applies to both networks; keep true until a dry run has been checked."
  type        = bool
  default     = true
}

variable "run_args" {
  description = "Extra arguments for `yolo run`, e.g. [\"--skip\", \"TRX\", \"--skip\", \"XRP\"] to leave coins untouched."
  type        = list(string)
  default     = []
}

variable "image_tag" {
  description = "Tag of the image in the ECR repository that the tasks run."
  type        = string
  default     = "latest"
}

variable "hyperliquid_vault" {
  description = "Account address holding the funds, empty if the key is the trading account itself."
  type        = string
  default     = ""
}

variable "extra_env" {
  description = "Further settings from example.env, e.g. { TRADE_BUFFER = \"0.05\", TIMEZONE = \"UTC\" }. Applied to every task."
  type        = map(string)
  default     = {}
}
