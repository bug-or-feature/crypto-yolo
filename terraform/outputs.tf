output "container_name" {
  description = "Run the job with `docker start -a <name>`."
  value       = docker_container.yolo.name
}

output "data_volume" {
  description = "Docker volume holding DATA_DIR."
  value       = docker_volume.data.name
}

output "image_id" {
  value = docker_image.yolo.image_id
}

output "dry_run" {
  description = "Whether the container sends orders."
  value       = var.dry_run
}
