output "region" {
  value = "eu-west-3"
}

output "cluster_name" {
  value = aws_eks_cluster.cloudfusion.name
}

output "cluster_arn" {
  value = aws_eks_cluster.cloudfusion.arn
}

output "api_server" {
  value = aws_eks_cluster.cloudfusion.endpoint
}

output "vpc_id" {
  value = aws_vpc.cloudfusion.id
}

output "subnet_ids" {
  value = [for subnet in aws_subnet.public : subnet.id]
}

output "cluster_security_group_id" {
  value = aws_eks_cluster.cloudfusion.vpc_config[0].cluster_security_group_id
}

output "worker_group" {
  value = aws_eks_node_group.worker.node_group_name
}
