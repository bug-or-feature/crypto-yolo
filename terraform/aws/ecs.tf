locals {
  image = "${aws_ecr_repository.yolo.repository_url}:${var.image_tag}"

  log_options = {
    for env in keys(local.envs) : env => {
      "awslogs-group"         = aws_cloudwatch_log_group.yolo.name
      "awslogs-region"        = var.region
      "awslogs-stream-prefix" = env
    }
  }

  base_env = { for env in keys(local.envs) : env => merge(
    {
      HL_ENV        = env
      WEIGHT_SOURCE = "api"
      DATA_DIR      = "s3://${aws_s3_bucket.data.bucket}/${env}"
    },
    var.extra_env,
  ) }
}

resource "aws_ecs_task_definition" "run" {
  for_each                 = local.envs
  family                   = "yolo-run-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([{
    name      = "yolo"
    image     = local.image
    essential = true
    command   = concat(["run"], var.run_args)
    # lets the app cancel its own resting orders on SIGTERM
    stopTimeout = 60

    environment = [for k, v in merge(
      local.base_env[each.key],
      {
        DRY_RUN               = var.dry_run ? "1" : "0"
        "${each.value}_VAULT" = var.hyperliquid_vault
      },
    ) : { name = k, value = v }]

    secrets = [
      { name = "${each.value}_PK", valueFrom = aws_secretsmanager_secret.hyperliquid_pk[each.key].arn },
      { name = "RW_API_KEY", valueFrom = aws_secretsmanager_secret.rw_api_key.arn },
      { name = "ALERT_WEBHOOK_URL", valueFrom = aws_secretsmanager_secret.alert_webhook_url.arn },
    ]

    logConfiguration = {
      logDriver = "awslogs"
      options   = local.log_options[each.key]
    }
  }])
}

resource "aws_ecs_task_definition" "check" {
  for_each                 = local.envs
  family                   = "yolo-check-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  container_definitions = jsonencode([{
    name      = "yolo"
    image     = local.image
    essential = true
    command   = ["check-run", "--by", var.check_by_utc]

    environment = [for k, v in local.base_env[each.key] : { name = k, value = v }]

    secrets = [
      { name = "ALERT_WEBHOOK_URL", valueFrom = aws_secretsmanager_secret.alert_webhook_url.arn },
    ]

    logConfiguration = {
      logDriver = "awslogs"
      options   = local.log_options[each.key]
    }
  }])
}
