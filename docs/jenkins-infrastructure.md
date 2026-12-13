# Phase 6 · CloudFusion infrastructure runbook

This runbook covers the existing `cloudfusion-infrastructure` Pipeline and the two independent Terraform roots. Run the operational commands manually from the CloudFusion repository root using reviewed identities and a private operator shell.

| Target | Cluster and worker | Network and state |
| --- | --- | --- |
| AWS | EKS standard mode in `eu-west-3`, one x86_64 on-demand managed worker. Default `t3a.medium` has 2 vCPU and 4 GiB. | Dedicated VPC with two public subnets in distinct AZs and an internet gateway. The worker uses the EKS-created cluster security group with only self-referenced ingress. No SSH access is configured. The cluster has private API access for nodes and a CIDR-limited public API for operators. S3 encrypts state and uses native `.tflock` locking. |
| OCI | OKE Basic in `af-casablanca-1` in the existing CloudFusion compartment. One managed x86_64 VM.Standard.E5.Flex worker at 1 OCPU and 4 GB, running Oracle Linux 9.8 with OKE v1.37.1. | Dedicated VCN with separate public API and worker subnets, Flannel overlay, explicit security lists, and an internet gateway for OCI services and GHCR. The public API allows operator CIDRs on TCP/6443 and private worker traffic on the required ports. OCI Object Storage encrypts state and uses a native `.lock` object. |

Both worker designs use outbound connectivity via public addresses without public application ingress. The application chart uses a ClusterIP Service. The OCI public subnets each have a single internet route and restricted ingress to avoid asymmetric routing through competing gateways. No NAT gateways, public load balancers, or observability stacks are created. [EKS managed nodes](https://docs.aws.amazon.com/eks/latest/userguide/create-managed-node-group.html) · [OKE network rules](https://docs.oracle.com/en-us/iaas/Content/ContEng/Concepts/contengnetworkconfig.htm)

## 1. Discover capacity and choose inputs

Use Terraform 1.12 or newer with the same reviewed release on the operator workstation and Jenkins infrastructure agent. Use a compatible kubectl version for the selected cluster versions. On operator and cloud deployment hosts, install AWS CLI v2 and OCI CLI from the vendors' instructions, and check the installed tools with `aws --version` and `oci --version`. Terraform and the native backends use provider/SDK credentials, so the Jenkins infrastructure agent itself needs Terraform, Python 3, Git, GNU timeout and CA certificates. [Terraform 1.12 release notes](https://github.com/hashicorp/terraform/blob/v1.12.0/CHANGELOG.md) · [AWS CLI installation](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) · [OCI CLI installation](https://docs.oracle.com/en-us/iaas/Content/API/SDKDocs/cliinstall.htm)

The operator confirmed EKS 1.37 and t3a.medium in Paris, plus OKE v1.37.1 and VM.Standard.E5.Flex capacity and quota in Casablanca. The earlier A1.Flex worker failed with OUT_OF_HOST_CAPACITY. Reuse the existing OKE control plane and network. Use the following discovery commands to check the selected options again before provisioning. Use the operator's authenticated AWS profile and OCI profile. Set `OCI_COMPARTMENT_ID` to the existing CloudFusion compartment OCID and `OCI_TENANCY_OCID` to the tenancy OCID.

```bash
aws sts get-caller-identity
aws eks describe-cluster-versions --region eu-west-3 --version-status STANDARD_SUPPORT
aws ec2 describe-availability-zones --region eu-west-3 \
  --filters Name=state,Values=available Name=opt-in-status,Values=opt-in-not-required
aws ec2 describe-instance-type-offerings --region eu-west-3 --location-type availability-zone \
  --filters Name=instance-type,Values=t3a.medium
aws ec2 describe-instance-types --region eu-west-3 --instance-types t3a.medium

oci iam region-subscription list --tenancy-id "$OCI_TENANCY_OCID"
oci iam availability-domain list --region af-casablanca-1 --compartment-id "$OCI_TENANCY_OCID"
oci ce cluster-options get --region af-casablanca-1 --cluster-option-id all
oci ce node-pool-options get --region af-casablanca-1 --node-pool-option-id all \
  --compartment-id "$OCI_COMPARTMENT_ID" \
  --node-pool-os-arch X86_64 --node-pool-k8s-version v1.37.1 --should-list-all-patch-versions true
read -rp 'Casablanca availability domain: ' oci_ad
oci compute shape list --region af-casablanca-1 --compartment-id "$OCI_COMPARTMENT_ID" \
  --availability-domain "$oci_ad" --all
```

Verify AWS EC2 capacity and service quotas in both selected AZs. For OCI, confirm tenancy subscription, OKE Basic access, a compatible cluster and worker Kubernetes version, an x86_64 Oracle Linux 9.8 OKE image OCID returned for v1.37.1, and VM.Standard.E5.Flex capacity for one OCPU and 4 GB in the chosen AD. Confirm limits for Compute, boot volume and public IPs. Discovery lists supported options and does not reserve capacity. If a regional service, worker image or capacity is unavailable, leave that provider disabled and resolve the prerequisite. The roots stay in the specified regions. [EKS version lifecycle](https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html) · [OKE images and shapes](https://docs.oracle.com/en-us/iaas/Content/ContEng/Reference/contengimagesshapes.htm)

## 2. Administrator prerequisites and state buckets

- **AWS.** Create the EKS cluster role with the supplied [EKS trust policy](../infrastructure/iam/aws-eks-cluster-trust.json) and attach `AmazonEKSClusterPolicy`. Create the EC2 node role with the supplied [EC2 trust policy](../infrastructure/iam/aws-eks-worker-trust.json) and attach `AmazonEKSWorkerNodePolicy`, `AmazonEC2ContainerRegistryPullOnly` and `AmazonEKS_CNI_Policy`. For this PoC the CNI runs with node-role permissions. If absent, the administrator creates the service-linked roles for `eks.amazonaws.com`, `eks-nodegroup.amazonaws.com`, and `autoscaling.amazonaws.com`. Keep the roles through teardown. Create distinct Kubernetes bootstrap and deployment IAM roles. Use their permanent IAM role ARNs, and grant each `eks:DescribeCluster` on the PoC cluster and its intended assume-role trust. Render and attach the [provisioning policy](../infrastructure/iam/aws-provisioning.json.example) and [state policy](../infrastructure/iam/aws-state.json.example) to `cloudfusion-terraform`. Replace every named placeholder. Test the scoped policy in the PoC account and diagnose specific denied API calls before making any permission changes. [EKS cluster IAM role](https://docs.aws.amazon.com/eks/latest/userguide/cluster-iam-role.html) · [EKS node IAM role](https://docs.aws.amazon.com/eks/latest/userguide/create-node-role.html) · [EKS IAM action reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_eks.html)
- **OCI.** Create separate provisioning and deployment users/groups and register their signing public keys. Render the [OCI policy statements](../infrastructure/iam/oci-policies.txt.example) for the actual groups, compartment IDs and dedicated state bucket. Qualify group names with their identity domain if needed. The provisioning group owns OKE, network, and worker lifecycle within CloudFusion. Compartment discovery uses inspect access at tenancy scope. Keep the deployment group separate and grant it Kubernetes RBAC after cluster creation. The bucket is dedicated to this root because the OCI state permissions cover objects within it. [OKE IAM permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/contengpolicyreference.htm) · [OCI Object Storage permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/objectstoragepolicyreference.htm)

Create the AWS bucket separately as an authorized administrator if it does not exist. Set `AWS_STATE_BUCKET` to its actual name. Reuse the accessible OCI bucket `cloudfusion-tfstate` after checking privacy, encryption, versioning, and the intended state key. Use the real Object Storage namespace returned by the OCI CLI. Match the actual bucket regions in the input files.

```bash
aws s3api create-bucket --region eu-west-3 --bucket "$AWS_STATE_BUCKET" \
  --create-bucket-configuration LocationConstraint=eu-west-3
aws s3api put-public-access-block --region eu-west-3 --bucket "$AWS_STATE_BUCKET" \
  --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --region eu-west-3 --bucket "$AWS_STATE_BUCKET" \
  --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --region eu-west-3 --bucket "$AWS_STATE_BUCKET" \
  --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

oci_namespace=$(oci os ns get --region af-casablanca-1 --query data --raw-output)
oci os bucket get --region af-casablanca-1 --namespace-name "$oci_namespace" --bucket-name cloudfusion-tfstate
```

Terraform uses the default workspace, one bucket/key per root, and the same state location for manual and Jenkins runs. AWS object permissions cover the state and its native lock. OCI uses server-side encryption with the service-managed key by default. Keep state versions and backups private, and retain both buckets through infrastructure teardown. [S3 backend permissions and locking](https://developer.hashicorp.com/terraform/language/backend/s3) · [Native OCI backend](https://developer.hashicorp.com/terraform/language/backend/oci)

## 3. Generate provider lockfiles and initialize manually

For initial lockfile generation, run from the repository root. The provider installer downloads real providers. Review the sources, selected versions and checksums, then commit both generated `.terraform.lock.hcl` files. Jenkins requires them and uses read-only lockfile mode. If your Terraform hosts include additional platforms, add those platforms to the lock command.

```bash
terraform fmt -recursive infrastructure/terraform
for root in infrastructure/terraform/{aws,oci}; do
  terraform -chdir="$root" init -backend=false -input=false
  terraform -chdir="$root" providers lock -platform=linux_amd64
  terraform -chdir="$root" validate
done
git add infrastructure/terraform/aws/.terraform.lock.hcl infrastructure/terraform/oci/.terraform.lock.hcl
```

Create private copies of the [AWS input template](../infrastructure/terraform/aws/operator.json.example) and [OCI input template](../infrastructure/terraform/oci/operator.json.example). Enter the discovered versions, shape/image/AD, CIDRs, role ARNs, state location, and OCI compartment. Keep credentials in the native AWS and OCI profile files or approved credential environment. For manual Terraform, select the AWS profile with `AWS_PROFILE`. Use the intended OCI `[DEFAULT]` profile or point both the provider and backend at the same named profile via `OCI_CONFIG_FILE_PROFILE` and `OCI_config_file_profile`, respectively. The OCI CLI's `OCI_CLI_PROFILE` is separate. Use your own public egress CIDR and the deployment agent's public egress CIDR. Verify the address after VPN or proxy changes.

For each provider set `target` to `AWS` or `OCI`, and `inputs` to the absolute path to its reviewed operator JSON. Run this in Bash. The staging code shares Jenkins' validators and writes only the selected root into a private directory.

```bash
read -rp 'Provider (AWS or OCI): ' target
read -rp 'Absolute path to reviewed operator JSON: ' inputs
umask 077
export TF_WORKSPACE=default
tf_work=$(mktemp -d)
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=jenkins/scripts python3 - "$target" "$inputs" "$tf_work" <<'PY'
import shutil
import sys
from pathlib import Path
import infrastructure as infra

target, inputs, work = sys.argv[1:]
infra.parameters(target, "plan")
source = infra.target_root(Path.cwd(), target)
location, variables = infra.operator_config(inputs, target)
backend = infra.backend_config(source, target, location)
for path in sorted(source.glob("*.tf")) + [source / ".terraform.lock.hcl"]:
    shutil.copyfile(path, Path(work) / path.name)
infra.write_json(Path(work) / "backend.tf.json", {"terraform": {"backend": {infra.BACKENDS[target]: backend}}})
infra.write_json(Path(work) / "operator.tfvars.json", variables)
PY
terraform -chdir="$tf_work" init -input=false -lockfile=readonly -lock-timeout=60s
terraform -chdir="$tf_work" workspace show
terraform -chdir="$tf_work" validate
terraform -chdir="$tf_work" plan -input=false -lock-timeout=60s \
  -var-file=operator.tfvars.json -out=apply.tfplan
terraform -chdir="$tf_work" show apply.tfplan
```

Confirm the workspace prints `default` and review the complete plan privately. For OCI worker recovery, complete the [worker-only plan check](#review-the-next-oci-plan-before-applying) before approval. Keep the same reviewed file for apply. Run the apply command only after operator approval.

```bash
terraform -chdir="$tf_work" apply -input=false -lock-timeout=60s apply.tfplan
terraform -chdir="$tf_work" output
```

Keep the chosen credentials and configuration available for future review. Store any recovery state securely if Terraform reports a failed remote write. Otherwise, remove the private working directory when finished since it contains backend metadata and plans. Terraform rejects stale plans. Create and review a fresh plan after any manual or Jenkins change.

### Review the next OCI plan before applying

Keep the same OCI backend region, bucket, namespace and key, and the same existing OKE cluster version, compartment and API CIDRs. In the OCI operator JSON, set worker_shape to VM.Standard.E5.Flex, worker_ocpus to 1, worker_memory_gib to 4, and use the x86_64 OL 9.8 OKE image OCID returned by discovery. Update the cloudfusion-oci-inputs binding if using Jenkins. The managed resource address remains oci_containerengine_node_pool.worker.

Use the normal saved plan from section 3. Check the plan locally before applying it. This check requires exactly one managed create and verifies the worker address, shape, Kubernetes version, size, CPU, memory and selected image. Terraform data-source reads are allowed.

```bash
set -o pipefail
worker_image_id=$(jq -er '.worker_image_id' "$tf_work/operator.tfvars.json")
terraform -chdir="$tf_work" show -json apply.tfplan | jq -e --arg image "$worker_image_id" '
  [.resource_changes[] | select(.mode == "managed" and .change.actions != ["no-op"])]
  | length == 1 and .[0].address == "oci_containerengine_node_pool.worker"
    and .[0].change.actions == ["create"]
    and (.[0].change.after | .node_shape == "VM.Standard.E5.Flex"
      and .kubernetes_version == "v1.37.1" and .node_config_details[0].size == 1
      and .node_shape_config[0].ocpus == 1 and .node_shape_config[0].memory_in_gbs == 4
      and .node_source_details[0].image_id == $image)
'
```

If the check fails, stop before applying. The failed pool may still exist in state or in OCI, or the plan may reflect other drift. Review the actual pool and state with the operator. For this recovery, apply the exact locally reviewed plan using the section 3 command. A separately generated Jenkins plan needs its own review.

## 4. Jenkins job and agent setup

1. Register a dedicated restricted Linux agent labeled `cloudfusion-infra`, one executor, on a different host or VM from the Docker-socket build agent. Keep the controller separate and give this agent no Docker socket, no application workspaces and no application credentials. Restrict which jobs may schedule there and who can configure the job, use Replay or change its trusted SCM. A label alone is scheduling metadata. Keep `cloudfusion-local` for the build and Kind deployment.
2. Put reviewed operator input files into folder-scoped Jenkins Secret file credentials `cloudfusion-aws-inputs` and `cloudfusion-oci-inputs`. These contain location and variables only. Bind AWS [default] INI credentials as `cloudfusion-aws-credentials`, including the session token for temporary credentials. For OCI use signing-key Secret file `cloudfusion-oci-api-key` and secret text credentials `cloudfusion-oci-tenancy-ocid`, `cloudfusion-oci-user-ocid`, and `cloudfusion-oci-fingerprint`. The OCI runner expects an unencrypted signing key held in Jenkins' protected credential store. Use separate OCI CLI profiles for operator and deployer, and rotate keys independently. [OCI provider authentication](https://docs.oracle.com/en-us/iaas/Content/dev/terraform/configuring.htm)
3. In Jenkins, configure `cloudfusion-infrastructure` as **Pipeline script from SCM**, script path `jenkins/pipelines/infrastructure.Jenkinsfile`, against the protected revision containing the roots and generated provider lockfiles. It needs Declarative Pipeline, Git, Credentials Binding and Pipeline Input Step. The [policy](../jenkins/infrastructure-policy.json) fixes the roots and backend types. Keep the operator groups `cloudfusion-infra-apply` and `cloudfusion-infra-destroy` separate. Jenkins administrators can respond regardless of submitter lists. [Jenkins input permissions](https://www.jenkins.io/doc/pipeline/steps/pipeline-input-step/)
4. Run `TARGET_PROVIDER=AWS`, `INFRA_ACTION=plan`, then repeat for OCI if discovery passed. The runner copies the Terraform tree into a private directory and stages the validated inputs for the selected root, filters checkout tfvars and ambient Terraform flags, and verifies the initialized backend. It archives only the review digest, metadata and resource change counts. If they are insufficient, use the private operator workflow above to review a full plan before authorizing any change.
5. Run a fresh `apply` job and approve its saved digest. A `destroy` job creates a destroy-only plan and requires the separately authorized typed phrase `DESTROY AWS` or `DESTROY OCI`. The runner hashes the saved plan before execution. The job serializes its builds, and both backends retain native operation locks for coordination with manual clients. [Terraform saved plans](https://developer.hashicorp.com/terraform/cli/commands/apply#saved-plan-mode)

## 5. Authorize Kubernetes and register real cloud contexts

Keep `JENKINS_CLOUD_ENABLED=false` through manual live validation. Use the [dedicated cloud deployment agent](../jenkins/cloud-agent/README.md) to run `cloudfusion-cloud-deploy` in its own Docker container on the trusted PoC workstation. It uses only the Kubernetes deployment identities and the GHCR pull credential. Keep Terraform and state credentials on the infrastructure agent. The local build agent's Docker socket and the workstation's administrators can still access secrets on the same host. This setup requires trusted jobs and operators. Separate hosts or VMs provide an isolation boundary for credentialed workloads.

From the operator's shell, use separate credentials for administration and for the deployer. Set `EKS_ADMIN_ROLE_ARN`, `EKS_DEPLOY_ROLE_ARN`, `OKE_CLUSTER_ID` (the OCI Terraform `cluster_id` output), `OCI_DEPLOY_GROUP_OCID`, `OCI_ADMIN_PROFILE` and `OCI_DEPLOY_PROFILE`. Use a caller allowed to assume both specified EKS roles, or generate each config under the appropriate identity. The OKE admin must already be authorized to bootstrap RBAC in this cluster, for example as the creator or an existing authorized administrator.

```bash
umask 077
kube_dir=$(mktemp -d)
aws eks update-kubeconfig --region eu-west-3 --name cloudfusion-eks \
  --role-arn "$EKS_ADMIN_ROLE_ARN" --alias cloudfusion-eks-admin --kubeconfig "$kube_dir/eks-admin"
aws eks update-kubeconfig --region eu-west-3 --name cloudfusion-eks \
  --role-arn "$EKS_DEPLOY_ROLE_ARN" --alias cloudfusion-eks --kubeconfig "$kube_dir/eks-deploy"

oci ce cluster create-kubeconfig --region af-casablanca-1 --cluster-id "$OKE_CLUSTER_ID" \
  --file "$kube_dir/oke-admin" --kube-endpoint PUBLIC_ENDPOINT --token-version 2.0.0 --profile "$OCI_ADMIN_PROFILE"
oci ce cluster create-kubeconfig --region af-casablanca-1 --cluster-id "$OKE_CLUSTER_ID" \
  --file "$kube_dir/oke-deploy" --kube-endpoint PUBLIC_ENDPOINT --token-version 2.0.0 --profile "$OCI_DEPLOY_PROFILE" --with-auth-context
oke_context=$(kubectl --kubeconfig "$kube_dir/oke-deploy" config current-context)
kubectl --kubeconfig "$kube_dir/oke-deploy" config rename-context "$oke_context" cloudfusion-oke

kubectl --kubeconfig "$kube_dir/eks-admin" apply -f infrastructure/iam/cloudfusion-deployer-rbac.yaml
sed "s/cloudfusion-deployers/$OCI_DEPLOY_GROUP_OCID/g" infrastructure/iam/cloudfusion-deployer-rbac.yaml |
  OCI_CLI_PROFILE="$OCI_ADMIN_PROFILE" kubectl --kubeconfig "$kube_dir/oke-admin" apply -f -

KUBECONFIG="$kube_dir/eks-deploy:$kube_dir/oke-deploy" kubectl config view --raw --flatten > "$kube_dir/deploy-config"
chmod 600 "$kube_dir/deploy-config"
```

If both deployment contexts and RBAC already work, reuse the existing deployment kubeconfig and skip the admin bootstrap commands above. Mount the deployment kubeconfig and its dedicated exec credentials read-only as described in the [agent setup](../jenkins/cloud-agent/README.md#2-register-the-node-and-prepare-credentials). This dedicated-cluster RBAC permits dynamically creating namespaces and managing Helm Secrets and the app resources across them. Use these clusters only for trusted PoC workloads. [EKS access entries](https://docs.aws.amazon.com/eks/latest/userguide/creating-access-entries.html) · [OKE kubeconfig and RBAC](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengaccessingclusterkubectl.htm) · [OKE group bindings](https://docs.oracle.com/en-us/iaas/Content/ContEng/Concepts/contengaboutaccesscontrol.htm)

Check for one Ready amd64 worker on each cluster from the operator shell. Reapply the deployment RBAC when upgrading an existing cluster so Jenkins can read worker architecture.

```bash
kubectl --kubeconfig "$kube_dir/eks-admin" get nodes -L kubernetes.io/arch
OCI_CLI_PROFILE="$OCI_ADMIN_PROFILE" kubectl --kubeconfig "$kube_dir/oke-admin" get nodes -L kubernetes.io/arch
```

Then run the following from the cloud deployment agent as its service user. Include only the contexts provisioned and verified for this rollout. [kubectl authorization checks](https://kubernetes.io/docs/reference/kubectl/generated/kubectl_auth/kubectl_auth_can-i/)

```bash
for context in cloudfusion-eks cloudfusion-oke; do
  kubectl --context "$context" --request-timeout=10s get --raw /readyz
  kubectl --context "$context" auth can-i create namespaces
  kubectl --context "$context" auth can-i create deployments -n default
  kubectl --context "$context" auth can-i create pods --subresource=portforward -n default
  kubectl --context "$context" auth can-i get nodes
  kubectl --context "$context" config view --minify -o 'jsonpath={.clusters[0].cluster.server}{"\n"}'
done
```

Record the verified context names and actual HTTPS API servers from outputs and kubeconfig in `jenkins/policy.json` under `cloud_targets.AWS` and `cloud_targets.OCI` with keys `context` and `api_server`. Keep both values identical to the verified kubeconfigs. The existing deploy preflight pins these endpoints and checks TLS and API readiness. First submit an authorized manual `CLOUD` deploy of a valid published build and check the per-provider archived results and image pull. Then enable `JENKINS_CLOUD_ENABLED=true` in the backend's existing private Compose configuration, retaining its Jenkins credentials, and recreate the backend with the existing overlay.

```bash
docker compose -f docker-compose.yml -f docker-compose.jenkins.yml up -d --wait backend
```

Validate one cloud evaluation only after those checks. If only one provider is available, configure and select only that verified provider. Local validation retains the existing Kind context and agent.

## 6. Costs and teardown

AWS bills the cluster even when idle. Account for EKS, EC2, EBS boot disks, public IPv4, cross-AZ traffic, egress, S3 versions and requests, and possible burst CPU charges for `t3a.medium`. For OCI, worker compute is node hours × (1 × E5 OCPU hourly rate + 4 × E5 memory GB-hour rate). One x86 OCPU represents two vCPUs. Use the Standard E5 rates for your region and account, and add boot volume, Object Storage, public IP, and applicable network charges separately. OKE Basic control plane pricing is separate. Confirm regional terms and quotas before applying. Both clusters have one worker, so maintenance or a lost node can interrupt workloads. Node pools manage their own worker lifecycle with no workload autoscaling configured. [EKS pricing](https://aws.amazon.com/eks/pricing/) · [AWS IPv4 pricing](https://aws.amazon.com/vpc/pricing/) · [OCI Cloud price list](https://www.oracle.com/cloud/price-list/)

Disable new CLOUD evaluations, let deployments finish, and check the cluster for any workload-created cloud resources before teardown. Keep credentials, state buckets and locks available. Use the Jenkins destroy gate or the same manually initialized working directory for the intended provider. Review the saved destroy plan and confirm the exact provider. For manual execution:

```bash
terraform -chdir="$tf_work" plan -destroy -input=false -lock-timeout=60s \
  -var-file=operator.tfvars.json -out=destroy.tfplan
terraform -chdir="$tf_work" show destroy.tfplan
if read -rp "Type DESTROY $target to apply the reviewed plan: " confirmation &&
   [[ "$confirmation" == "DESTROY $target" ]]; then
  terraform -chdir="$tf_work" apply -input=false -lock-timeout=60s destroy.tfplan
fi
terraform -chdir="$tf_work" state list
```

Verify the provider inventory for the selected region and reconcile any unattached disks, public IPs or externally created resources. Leave the state buckets and administrator-created IAM prerequisites in place until the final state is confirmed and audited. A failed apply may still create resources. Inspect state and inventory before retrying, and force-unlock only after confirming the original writer is gone. Remove retired contexts from policy and preserve the existing Kind setup.
