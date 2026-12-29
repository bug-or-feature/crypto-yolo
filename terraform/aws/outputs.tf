output "ecr_repository_url" {
  value = aws_ecr_repository.yolo.repository_url
}

output "data_bucket" {
  value = aws_s3_bucket.data.bucket
}

output "cluster" {
  value = aws_ecs_cluster.yolo.name
}

output "set_secret_commands" {
  description = "Run these to store the secret values; they never pass through Terraform."
  value = concat(
    [for env, s in aws_secretsmanager_secret.hyperliquid_pk : "aws secretsmanager put-secret-value --region ${var.region} --secret-id ${s.name} --secret-string 'YOUR_${upper(env)}_PRIVATE_KEY'"],
    [
      "aws secretsmanager put-secret-value --region ${var.region} --secret-id ${aws_secretsmanager_secret.rw_api_key.name} --secret-string 'YOUR_RW_API_KEY'",
      "aws secretsmanager put-secret-value --region ${var.region} --secret-id ${aws_secretsmanager_secret.alert_webhook_url.name} --secret-string 'YOUR_WEBHOOK_URL'",
    ],
  )
}

output "push_image_commands" {
  description = "Build the image with the S3 driver and push it to ECR."
  value = [
    "aws ecr get-login-password --region ${var.region} | docker login --username AWS --password-stdin ${split("/", aws_ecr_repository.yolo.repository_url)[0]}",
    "docker build --platform linux/amd64 --build-arg EXTRA_PACKAGES=s3fs -t ${aws_ecr_repository.yolo.repository_url}:${var.image_tag} .",
    "docker push ${aws_ecr_repository.yolo.repository_url}:${var.image_tag}",
  ]
}

output "run_task_commands" {
  description = "Start a job by hand, outside its schedule."
  value = {
    for env in keys(local.envs) : env => "aws ecs run-task --region ${var.region} --cluster ${aws_ecs_cluster.yolo.name} --launch-type FARGATE --task-definition ${aws_ecs_task_definition.run[env].family} --network-configuration 'awsvpcConfiguration={subnets=[${join(",", data.aws_subnets.default.ids)}],securityGroups=[${aws_security_group.task.id}],assignPublicIp=ENABLED}'"
  }
}
