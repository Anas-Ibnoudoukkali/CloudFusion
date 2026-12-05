# CloudFusion application chart

This chart deploys one stateless Linux HTTP workload as an `apps/v1` Deployment and a `v1` ClusterIP Service. It uses Kubernetes APIs shared by Kind, EKS, and OKE. Use an existing namespace and an image accessible from the cluster's Linux nodes.

For a dedicated workload namespace and rollout-aware quota, follow the [namespace and quota guide](../../policies/README.md).

## Values from CloudFusion

| Application configuration | Helm values |
| --- | --- |
| `name` | `applicationName`. The original name appears in a resource annotation and a normalized name appears in a Kubernetes label. |
| `port` | `containerPort`. The Service exposes the same port through the named `http` target. |
| `replicas` | `replicaCount` |
| `resources.cpu_request`, `resources.memory_request` | `resources.requests.cpu`, `resources.requests.memory` |
| `resources.cpu_limit`, `resources.memory_limit` | `resources.limits.cpu`, `resources.limits.memory` |
| `health_check_endpoint` | `healthCheck.path` for both HTTP probes |

The Git repository, branch, Dockerfile, build context, target providers, and performance test settings belong to other parts of CloudFusion. The image repository and exactly one tag or canonical SHA-256 digest come from the build artifact. Use the digest to deploy the same image that was evaluated. Quote numeric tags and resource quantities in YAML, such as `"1.0"` and `"1"` CPU. Use `Always` if you intentionally deploy a mutable tag. The default pull policy is `IfNotPresent`. For private images, set `imagePullSecrets` to a list of `{name: existing-secret}` entries in the release namespace.

The chart requires an application name and image values. Its JSON Schema checks types, image identity, probe settings, and resource quantity syntax. CloudFusion validates resource bounds and request-to-limit ordering before the mapper runs. Use the Kubernetes server dry-run below to validate the rendered resources against the target cluster.

The Deployment and Service are named `app-<release>`. Use release names with lowercase letters, digits, and interior hyphens. Changing `applicationName` preserves resource names and selectors. Pods disable automatic service account token mounting, require a non-root user, use the runtime default seccomp profile, block privilege escalation, and drop all Linux capabilities. Use an image that declares a numeric non-root user and listens on all Pod interfaces. Ports 1024 and above are portable with these defaults. Both probes use the configured HTTP path. For slow startup, adjust `livenessProbe.initialDelaySeconds` or its failure budget.

### Generate values from an exported configuration

Export the saved CloudFusion configuration as `cloudfusion.yaml` and place it in the repository root. The commands below assume the export describes the Echo API example. Substitute the repository and tag for your built image, or replace `image_tag` with `image_digest` and pass its SHA-256 digest.

```bash
PYTHONPATH=backend backend/.venv/bin/python - <<'PY' > /tmp/cloudfusion-values.yaml
from pathlib import Path

import yaml
from app.schemas.applications import ApplicationConfig
from app.services.helm_values import map_helm_values

exported = yaml.safe_load(Path("cloudfusion.yaml").read_text(encoding="utf-8"))
config = ApplicationConfig.model_validate(exported["spec"])
values = map_helm_values(
    config,
    image_repository="docker.io/hashicorp/http-echo",
    image_tag="1.0.0",
)
print(yaml.safe_dump(values, sort_keys=False), end="")
PY
helm lint kubernetes/helm/application -f /tmp/cloudfusion-values.yaml
```

## Render and validate manually

Run from the repository root. The examples use [unprivileged Nginx](https://github.com/nginx/docker-nginx-unprivileged) on port 8080 and [HashiCorp HTTP Echo](https://github.com/hashicorp/http-echo/blob/v1.0.0/main.go) on port 5678.

```bash
chart=kubernetes/helm/application
namespace=default

helm lint "$chart" -f "$chart/examples/nginx.values.yaml"
helm lint "$chart" -f "$chart/examples/echo.values.yaml"
helm template demo-nginx "$chart" --namespace "$namespace" \
  -f "$chart/examples/nginx.values.yaml"
helm template demo-echo "$chart" --namespace "$namespace" \
  -f "$chart/examples/echo.values.yaml" > /tmp/cloudfusion-echo-manifests.yaml
```

To check admission and API schemas on a specific cluster, select its configured kubeconfig context and use a server dry-run in an existing namespace.

```bash
kubectl config current-context
kubectl -n "$namespace" apply --dry-run=server -f /tmp/cloudfusion-echo-manifests.yaml
```

## Install, inspect, upgrade, and uninstall manually

```bash
helm install demo-echo "$chart" --namespace "$namespace" \
  -f "$chart/examples/echo.values.yaml" --wait --timeout 5m
kubectl -n "$namespace" get deployment,service,pod \
  -l app.kubernetes.io/instance=demo-echo
kubectl -n "$namespace" port-forward service/app-demo-echo 18080:5678
```

While the port-forward runs, verify the health endpoint from another terminal.

```bash
curl -fsS http://127.0.0.1:18080/health
```

Stop the port-forward before uninstalling. Supply a complete overlay and use `--reset-values` when switching from tag to digest so the previous tag does not carry over.

```bash
helm upgrade demo-echo "$chart" --namespace "$namespace" --reset-values \
  -f "$chart/examples/echo.values.yaml" --set replicaCount=3 --wait --timeout 5m
helm uninstall demo-echo --namespace "$namespace"
```
