# CloudFusion workload namespaces and quotas

CloudFusion generates one namespace and one ResourceQuota per application, evaluation or deployment, and provider. Keeping provider in the identity lets an AWS and OCI evaluation use the same test cluster without sharing a namespace. The generators return Kubernetes manifests as Python dictionaries and make no cluster calls.

## Identity and lifecycle

The caller supplies the application UUID, operation kind, operation UUID, and provider through `WorkloadIdentity`. CloudFusion hashes that tuple into a name under the `cf-` prefix, so reserved namespaces such as `default` and `kube-system` are outside the generated name space. The same identity always yields the same name, including after an application rename. The Namespace and ResourceQuota carry matching ownership labels for the full IDs, operation kind, and provider.

1. **Create.** Resolve the operation to its application and provider, then apply the Namespace and quota before installing the corresponding Helm release. Use the same validated application configuration for Helm and quota sizing. For an evaluation, use its stored configuration snapshot.
2. **Reuse.** Retry with the same identity and verify the ownership labels on an existing namespace before adopting it. If labels differ or the namespace is terminating, stop and investigate. Keep one CloudFusion workload release per namespace. Apply the updated quota before changing replicas or resource requirements.
3. **Clean up evaluations.** Capture results and any needed diagnostics before uninstalling. After the evaluation completes or aborts, verify ownership and tear down the release and its namespace on the correct cluster.
4. **Clean up deployments.** Keep the namespace through upgrades. After an authorized undeployment, uninstall the release, verify ownership, and delete the exact namespace. Namespace deletion cascades to its contents. If it remains in `Terminating`, inspect remaining resources and finalizers.

The generators do not check the database association between the IDs or mutate resources. Labels help identify ownership and support cleanup. Kubernetes RBAC governs who may create, change, and delete resources. [Kubernetes namespaces](https://kubernetes.io/docs/concepts/overview/working-with-objects/namespaces/)

## Quota calculation and rollout headroom

The chart runs one application container per Pod and uses Kubernetes' default RollingUpdate strategy with 25% `maxSurge`, rounded up. The quota budgets **two generations**, so the Pod cap is twice the replica count. This includes the rounded surge and permits the new generation to run while old Pods finish terminating. Kubernetes can still count those Pods against quota while they are non-terminal. [Deployment rollout behavior](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#rolling-update-deployment) · [Resource quotas](https://kubernetes.io/docs/concepts/policy/resource-quotas/)

Each CPU and memory request and limit is multiplied by the Pod cap. The mapper uses the backend's resource validation and quantity conversions, with CPU totals in millicores and memory totals in MiB. For changes to replicas or resources, pass `previous_config` along with the new configuration. The cap doubles the larger replica count and the quota uses the larger per-Pod value for each resource. Apply that quota first, run the upgrade, then recompute the quota from the new configuration after old Pods are gone.

This budget assumes one rollout from a settled release. Overlapping rollouts, extra Pods, admission-injected sidecars or Pod overhead can consume the headroom. The quota is a maximum and provides no guarantee of available cluster capacity.

## Network isolation

A namespace provides naming, quota, and RBAC scope. Pods in different namespaces can still communicate when the cluster network permits it. The generated manifests contain no NetworkPolicy. In a future policy rollout, start with default-deny ingress and egress for workload Pods. Allow only necessary traffic, such as TCP and UDP DNS egress to the actual cluster resolver, workload HTTP ingress from selected evaluator or application-client Pods, and approved application dependencies. Test both allowed and denied paths from actual Pods. [Kubernetes NetworkPolicy](https://kubernetes.io/docs/concepts/services-networking/network-policies/)

NetworkPolicy enforcement requires a compatible network implementation enabled for the relevant nodes and workload network. For Kind, confirm the installed CNI enforces policies or use a supported alternative such as Calico. When using EKS's VPC CNI, verify that its policy support is enabled and the node type is supported. For OKE, verify the policy engine for the chosen network configuration, such as supported Calico integration. [Kind networking](https://kind.sigs.k8s.io/docs/user/configuration/#disable-default-cni) · [EKS NetworkPolicy](https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy-configure.html) · [OKE NetworkPolicy](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengsettingupcalico.htm)

## Manual validation on the existing Kind AWS test cluster

Run from the repository root with the backend virtual environment available. First confirm that the selected context points to the intended Kind test cluster.

```bash
context=$(kubectl config current-context)
printf 'Kubernetes context: %s\n' "$context"
```

Generate an isolated test namespace, quota, and a matching values overlay for the existing chart. This example uses two Nginx replicas and therefore generates a four-Pod limit. It gives the demo fresh UUIDs so it does not reuse the existing manual Nginx test namespace.

```bash
chart=kubernetes/helm/application
example_dir=$(mktemp -d)
namespace=$(PYTHONPATH=backend backend/.venv/bin/python - "$example_dir" <<'PY'
from pathlib import Path
import sys
from uuid import uuid4

import yaml

from app.models.status import Provider
from app.schemas.applications import ApplicationConfig
from app.services.helm_values import map_helm_values
from app.services.kubernetes_isolation import (
    WorkloadIdentity, namespace_manifest, namespace_name, resource_quota_manifest,
)

config = ApplicationConfig.model_validate({
    "name": "Static Website",
    "repository_url": "https://github.com/nginx/docker-nginx-unprivileged",
    "port": 8080,
    "replicas": 2,
    "health_check_endpoint": "/",
    "target_providers": ["AWS"],
    "resources": {
        "cpu_request": "100m", "cpu_limit": "250m",
        "memory_request": "64Mi", "memory_limit": "128Mi",
    },
})
identity = WorkloadIdentity(uuid4(), "evaluation", uuid4(), Provider.AWS)
output = Path(sys.argv[1])
(output / "isolation.yaml").write_text(yaml.safe_dump_all([
    namespace_manifest(identity), resource_quota_manifest(identity, config),
]), encoding="utf-8")
(output / "values.yaml").write_text(yaml.safe_dump(map_helm_values(
    config, image_repository="ghcr.io/nginx/nginx-unprivileged",
    image_tag="stable-alpine", image_pull_policy="Always",
)), encoding="utf-8")
print(namespace_name(identity))
PY
) || exit 1
printf 'Test namespace: %s\n' "$namespace"
```

Deploy only after quota status shows the expected cap.

```bash
cat "$example_dir/isolation.yaml"
helm lint "$chart" -f "$example_dir/values.yaml" &&
kubectl --context "$context" apply -f "$example_dir/isolation.yaml" &&
kubectl --context "$context" -n "$namespace" wait --for=jsonpath='{.status.hard.pods}'=4 \
  resourcequota/cloudfusion-workload --timeout=60s &&
helm --kube-context "$context" upgrade --install quota-demo "$chart" -n "$namespace" \
  -f "$example_dir/values.yaml" --wait --timeout 5m
```

Exercise a rolling upgrade by changing the application label in the Pod template. This produces a new generation with the same replica count and resources.

```bash
helm --kube-context "$context" upgrade quota-demo "$chart" -n "$namespace" \
  -f "$example_dir/values.yaml" --set-string applicationName="Static Website Rollout" \
  --wait --timeout 5m
```

To check enforcement, scale the isolated test release to five Pods. The controller should report a quota rejection for the fifth Pod. The aggregate CPU and memory caps also cover four Pods under these settings.

```bash
kubectl --context "$context" -n "$namespace" scale deployment/app-quota-demo --replicas=5
kubectl --context "$context" -n "$namespace" wait --for=jsonpath='{.status.readyReplicas}'=4 \
  deployment/app-quota-demo --timeout=2m
kubectl --context "$context" -n "$namespace" describe resourcequota cloudfusion-workload
kubectl --context "$context" -n "$namespace" get events --field-selector reason=FailedCreate
kubectl --context "$context" -n "$namespace" scale deployment/app-quota-demo --replicas=2
```

Confirm the namespace labels match the generated file. Delete only this test namespace after uninstalling its release.

```bash
kubectl --context "$context" get namespace "$namespace" --show-labels
helm --kube-context "$context" uninstall quota-demo -n "$namespace" &&
kubectl --context "$context" delete namespace "$namespace" --wait --timeout=120s
```
