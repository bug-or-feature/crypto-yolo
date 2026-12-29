locals {
  schedules = merge(
    { for env in keys(local.envs) : "run-${env}" => {
      task_definition = aws_ecs_task_definition.run[env].arn_without_revision
      cron            = "cron(${local.run_minute} ${local.run_hour} * * ? *)"
    } },
    { for env in keys(local.envs) : "check-${env}" => {
      task_definition = aws_ecs_task_definition.check[env].arn_without_revision
      cron            = "cron(${local.check_minute} ${local.check_hour} * * ? *)"
    } },
  )
}

# retries are off: a failed run is looked at by a person, never repeated automatically
resource "aws_scheduler_schedule" "yolo" {
  for_each                     = local.schedules
  name                         = "yolo-${each.key}"
  schedule_expression          = each.value.cron
  schedule_expression_timezone = "UTC"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_ecs_cluster.yolo.arn
    role_arn = aws_iam_role.scheduler.arn

    ecs_parameters {
      task_definition_arn = each.value.task_definition
      launch_type         = "FARGATE"
      task_count          = 1

      network_configuration {
        subnets          = data.aws_subnets.default.ids
        security_groups  = [aws_security_group.task.id]
        assign_public_ip = true
      }
    }

    retry_policy {
      maximum_retry_attempts = 0
    }
  }
}
