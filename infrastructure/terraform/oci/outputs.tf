output "region" {
  value = "af-casablanca-1"
}

output "cluster_id" {
  value = oci_containerengine_cluster.cloudfusion.id
}

output "cluster_name" {
  value = oci_containerengine_cluster.cloudfusion.name
}

output "api_server" {
  value = format("https://%s", trimprefix(oci_containerengine_cluster.cloudfusion.endpoints[0].public_endpoint, "https://"))
}

output "vcn_id" {
  value = oci_core_vcn.cloudfusion.id
}

output "api_subnet_id" {
  value = oci_core_subnet.api.id
}

output "worker_subnet_id" {
  value = oci_core_subnet.worker.id
}

output "worker_pool_id" {
  value = oci_containerengine_node_pool.worker.id
}
