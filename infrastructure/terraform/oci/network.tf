locals {
  name        = "cloudfusion-oke"
  api_cidr    = "10.50.0.0/28"
  worker_cidr = "10.50.1.0/24"
  tags        = { Project = "CloudFusion", ManagedBy = "Terraform" }
}

data "oci_core_services" "regional" {}

locals {
  regional_service = one([
    for service in data.oci_core_services.regional.services : service
    if startswith(service.cidr_block, "all-")
  ])
}

resource "oci_core_vcn" "cloudfusion" {
  compartment_id = var.compartment_id
  cidr_blocks    = ["10.50.0.0/16"]
  display_name   = local.name
  dns_label      = "cloudfusion"
  freeform_tags  = local.tags
}

resource "oci_core_internet_gateway" "public" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.cloudfusion.id
  display_name   = local.name
  enabled        = true
  freeform_tags  = local.tags
}

resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.cloudfusion.id
  display_name   = local.name
  freeform_tags  = local.tags

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.public.id
  }
}

resource "oci_core_security_list" "api" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.cloudfusion.id
  display_name   = "${local.name}-api"
  freeform_tags  = local.tags

  dynamic "ingress_security_rules" {
    for_each = setunion(var.api_endpoint_cidrs, toset([local.worker_cidr]))

    content {
      protocol = "6"
      source   = ingress_security_rules.value
      tcp_options {
        min = 6443
        max = 6443
      }
    }
  }

  ingress_security_rules {
    protocol = "6"
    source   = local.worker_cidr
    tcp_options {
      min = 12250
      max = 12250
    }
  }

  ingress_security_rules {
    protocol = "1"
    source   = local.worker_cidr
    icmp_options {
      type = 3
      code = 4
    }
  }

  egress_security_rules {
    protocol         = "6"
    destination      = local.regional_service.cidr_block
    destination_type = "SERVICE_CIDR_BLOCK"
    tcp_options {
      min = 443
      max = 443
    }
  }

  egress_security_rules {
    protocol    = "6"
    destination = local.worker_cidr
  }

  egress_security_rules {
    protocol    = "1"
    destination = local.worker_cidr
    icmp_options {
      type = 3
      code = 4
    }
  }
}

resource "oci_core_security_list" "worker" {
  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.cloudfusion.id
  display_name   = "${local.name}-worker"
  freeform_tags  = local.tags

  ingress_security_rules {
    protocol = "all"
    source   = local.worker_cidr
  }

  ingress_security_rules {
    protocol = "6"
    source   = local.api_cidr
  }

  ingress_security_rules {
    protocol = "1"
    source   = "0.0.0.0/0"
    icmp_options {
      type = 3
      code = 4
    }
  }

  # Stateful outbound traffic for bootstrap, Oracle services and GHCR.
  egress_security_rules {
    protocol    = "all"
    destination = "0.0.0.0/0"
  }
}

resource "oci_core_subnet" "api" {
  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.cloudfusion.id
  cidr_block                 = local.api_cidr
  display_name               = "${local.name}-api"
  dns_label                  = "okeapi"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.api.id]
  freeform_tags              = local.tags
}

resource "oci_core_subnet" "worker" {
  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.cloudfusion.id
  cidr_block                 = local.worker_cidr
  display_name               = "${local.name}-worker"
  dns_label                  = "okeworker"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.worker.id]
  freeform_tags              = local.tags
}
