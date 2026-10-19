output "vpc_id" {
  description = "ID of the deployment VPC."
  value       = aws_vpc.dfsha.id
}

output "instance_ids" {
  description = "EC2 instance IDs keyed by service name."
  value       = { for name, instance in aws_instance.compute : name => instance.id }
}

output "private_addresses" {
  description = "Private IPv4 addresses for all EC2 instances."
  value       = { for name, instance in aws_instance.compute : name => instance.private_ip }
}

output "namenode_urls" {
  description = "Private REST URLs to configure in DataNodes and the client."
  value = join(",", [
    for name in ["namenode1", "namenode2"] :
    "http://${aws_instance.compute[name].private_ip}:8000"
  ])
}

output "datanode_addresses" {
  description = "Private gRPC addresses advertised by DataNodes."
  value = {
    for name, instance in aws_instance.compute : name => "${instance.private_ip}:9001"
    if startswith(name, "datanode")
  }
}

output "postgres_endpoint" {
  description = "Private RDS writer endpoint without scheme or credentials."
  value       = aws_db_instance.dfsha.address
}

output "postgres_port" {
  description = "RDS PostgreSQL port."
  value       = aws_db_instance.dfsha.port
}

output "client_ssm_command" {
  description = "Run this AWS CLI command to open a shell on the client EC2."
  value       = "aws ssm start-session --target ${aws_instance.compute["client"].id} --region ${var.aws_region}"
}
