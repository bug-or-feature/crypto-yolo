data "aws_caller_identity" "current" {}

locals {
  envs = merge(
    var.enable_testnet ? { testnet = "HYPERLIQUID_TESTNET" } : {},
    var.enable_mainnet ? { mainnet = "HYPERLIQUID" } : {},
  )

  run_hour     = split(":", var.schedule_time_utc)[0]
  run_minute   = split(":", var.schedule_time_utc)[1]
  check_hour   = split(":", var.check_by_utc)[0]
  check_minute = split(":", var.check_by_utc)[1]

  secret_arns = concat(
    [for s in aws_secretsmanager_secret.hyperliquid_pk : s.arn],
    [aws_secretsmanager_secret.rw_api_key.arn, aws_secretsmanager_secret.alert_webhook_url.arn],
  )
}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

# no inbound traffic; the task only calls out to Hyperliquid, RobotWealth, S3 and the webhook
resource "aws_security_group" "task" {
  name        = "yolo-task"
  description = "YOLO job tasks: outbound only"
  vpc_id      = data.aws_vpc.default.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_ecr_repository" "yolo" {
  name                 = "yolo"
  image_tag_mutability = "MUTABLE"
  force_delete         = false

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "yolo" {
  repository = aws_ecr_repository.yolo.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep the last 10 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}

resource "aws_s3_bucket" "data" {
  bucket = "yolo-data-${data.aws_caller_identity.current.account_id}-${var.region}"
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "data" {
  bucket = aws_s3_bucket.data.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# the secrets are created empty; set their values with the commands in `terraform output`
resource "aws_secretsmanager_secret" "hyperliquid_pk" {
  for_each                = local.envs
  name                    = "yolo/${each.key}/hyperliquid_pk"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret" "rw_api_key" {
  name                    = "yolo/rw_api_key"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret" "alert_webhook_url" {
  name                    = "yolo/alert_webhook_url"
  recovery_window_in_days = 7
}

resource "aws_cloudwatch_log_group" "yolo" {
  name              = "/yolo"
  retention_in_days = 90
}

resource "aws_ecs_cluster" "yolo" {
  name = "yolo"
}
