data "aws_availability_zones" "available" {
  state = "available"

  filter {
    name   = "opt-in-status"
    values = ["opt-in-not-required"]
  }
}

data "aws_ec2_instance_type" "worker" {
  instance_type = var.instance_type
}

locals {
  name = "cloudfusion-eks"
  subnets = {
    first  = { zone = data.aws_availability_zones.available.names[0], cidr = "10.40.0.0/24" }
    second = { zone = data.aws_availability_zones.available.names[1], cidr = "10.40.1.0/24" }
  }
}

resource "aws_vpc" "cloudfusion" {
  cidr_block           = "10.40.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_internet_gateway" "egress" {
  vpc_id = aws_vpc.cloudfusion.id
  tags   = { Name = local.name }
}

resource "aws_subnet" "public" {
  for_each = local.subnets

  vpc_id                  = aws_vpc.cloudfusion.id
  availability_zone       = each.value.zone
  cidr_block              = each.value.cidr
  map_public_ip_on_launch = true
  tags                    = { Name = "${local.name}-${each.key}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.cloudfusion.id
  tags   = { Name = local.name }

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.egress.id
  }
}

resource "aws_route_table_association" "public" {
  for_each = aws_subnet.public

  subnet_id      = each.value.id
  route_table_id = aws_route_table.public.id
}

resource "aws_eks_cluster" "cloudfusion" {
  name     = local.name
  role_arn = var.cluster_role_arn
  version  = var.kubernetes_version

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }

  upgrade_policy {
    support_type = "STANDARD"
  }

  vpc_config {
    subnet_ids              = [for subnet in aws_subnet.public : subnet.id]
    endpoint_private_access = true
    endpoint_public_access  = true
    public_access_cidrs     = var.api_endpoint_cidrs
  }

  lifecycle {
    precondition {
      condition     = var.cluster_admin_principal_arn != var.deployment_principal_arn
      error_message = "Use distinct IAM roles for Kubernetes administration and deployment."
    }
  }
}

resource "aws_eks_access_entry" "admin" {
  cluster_name  = aws_eks_cluster.cloudfusion.name
  principal_arn = var.cluster_admin_principal_arn
  type          = "STANDARD"
}

resource "aws_eks_access_policy_association" "admin" {
  cluster_name  = aws_eks_access_entry.admin.cluster_name
  principal_arn = aws_eks_access_entry.admin.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"

  access_scope {
    type = "cluster"
  }
}

resource "aws_eks_access_entry" "deployer" {
  cluster_name      = aws_eks_cluster.cloudfusion.name
  principal_arn     = var.deployment_principal_arn
  kubernetes_groups = ["cloudfusion-deployers"]
  type              = "STANDARD"
}

resource "aws_eks_node_group" "worker" {
  cluster_name    = aws_eks_cluster.cloudfusion.name
  node_group_name = "cloudfusion-worker"
  node_role_arn   = var.worker_role_arn
  subnet_ids      = [for subnet in aws_subnet.public : subnet.id]
  version         = var.kubernetes_version
  ami_type        = "AL2023_x86_64_STANDARD"
  instance_types  = [var.instance_type]
  capacity_type   = "ON_DEMAND"
  disk_size       = 20

  scaling_config {
    desired_size = 1
    min_size     = 1
    max_size     = 1
  }

  update_config {
    max_unavailable = 1
    update_strategy = "MINIMAL"
  }

  # EKS attaches its generated cluster security group. It admits inbound from itself only.
  # No remote_access block, SSH key, or public worker ingress is configured.
  depends_on = [aws_route_table_association.public]

  lifecycle {
    precondition {
      condition     = contains(data.aws_ec2_instance_type.worker.supported_architectures, "x86_64")
      error_message = "The managed worker requires an x86_64 instance type."
    }
  }
}
