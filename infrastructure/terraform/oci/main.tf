resource "oci_containerengine_cluster" "cloudfusion" {
  compartment_id     = var.compartment_id
  name               = local.name
  vcn_id             = oci_core_vcn.cloudfusion.id
  kubernetes_version = var.kubernetes_version
  type               = "BASIC_CLUSTER"
  freeform_tags      = local.tags

  cluster_pod_network_options {
    cni_type = "FLANNEL_OVERLAY"
  }

  endpoint_config {
    subnet_id            = oci_core_subnet.api.id
    is_public_ip_enabled = true
  }

  options {
    add_ons {
      is_kubernetes_dashboard_enabled = false
      is_tiller_enabled               = false
    }

    kubernetes_network_config {
      pods_cidr     = "10.244.0.0/16"
      services_cidr = "10.96.0.0/16"
    }
  }
}

data "oci_containerengine_node_pool_option" "amd64" {
  node_pool_option_id            = "all"
  compartment_id                 = var.compartment_id
  node_pool_k8s_version           = var.kubernetes_version
  node_pool_os_arch               = "X86_64"
  should_list_all_patch_versions = true
}

resource "oci_containerengine_node_pool" "worker" {
  compartment_id     = var.compartment_id
  cluster_id         = oci_containerengine_cluster.cloudfusion.id
  name               = "cloudfusion-worker"
  kubernetes_version = var.kubernetes_version
  node_shape         = var.worker_shape
  freeform_tags      = local.tags

  node_shape_config {
    ocpus         = var.worker_ocpus
    memory_in_gbs = var.worker_memory_gib
  }

  node_source_details {
    source_type = "IMAGE"
    image_id    = var.worker_image_id
  }

  node_config_details {
    size = 1

    placement_configs {
      availability_domain = var.availability_domain
      subnet_id           = oci_core_subnet.worker.id
    }
  }

  lifecycle {
    precondition {
      condition = contains(data.oci_containerengine_node_pool_option.amd64.shapes, var.worker_shape) && contains([
        for source in data.oci_containerengine_node_pool_option.amd64.sources : source.image_id
        if source.source_type == "IMAGE" && try(
          startswith(source.source_name, "Oracle-Linux-9.8-") &&
          strcontains(source.source_name, "-OKE-${trimprefix(var.kubernetes_version, "v")}-"),
          false
        )
      ], var.worker_image_id)
      error_message = "Select the listed x86_64 E5 Flex shape and an Oracle Linux 9.8 OKE worker image for this Kubernetes version in Casablanca."
    }
  }
}
