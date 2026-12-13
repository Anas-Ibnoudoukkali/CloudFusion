# CloudFusion Jenkins cloud deployment agent

`cloudfusion-cloud-deploy` runs the existing CLOUD branch of `cloudfusion-deploy` on the amd64 PoC workstation. The image inherits the official Java 21 inbound-agent entrypoint and runs as `jenkins` (UID/GID 1000). The pipeline already selects this label, checks out trusted CloudFusion code, reads the existing `ghcr-pull-dockerconfig` Jenkins credential, and starts `/home/jenkins/agent/cloudfusion-venv/bin/python`. Keep that credential scoped to image pulls. Keep `JENKINS_CLOUD_ENABLED=false` through the manual live validation below.

| Component | Version |
| --- | --- |
| Jenkins inbound agent | `3396.ve02b_5cde31b_2-5-jdk21`, shared with the local agent |
| kubectl and Helm | `v1.37.2` and `v4.3.2`, with the local agent's amd64 checksums |
| AWS CLI | `2.43.7`, the versioned AWS Linux x86_64 installer verified with the AWS CLI public signing key |
| OCI CLI | `3.98.0`, in its own Python virtual environment |
| Deployment Python | Debian Python 3.13 with Pydantic `2.14.4` and PyYAML `6.0.4` |
| Git and system packages | The same signed Debian Trixie snapshot as the local agent |

The AWS installer signature is checked against the public key in this directory, with fingerprint `FB5D B77F D5C1 18B8 0511 ADA8 A631 0ACC 4672 475C`. OCI and the deployment virtual environment resolve their transitive packages from PyPI at build time. [AWS installer and signing key](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) · [OCI CLI release](https://pypi.org/project/oci-cli/3.98.0/) · [kubectl version skew](https://kubernetes.io/releases/version-skew-policy/#kubectl) · [Helm version skew](https://helm.sh/docs/topics/version_skew/)

**Same-host security limit.** The cloud container runs without a Docker socket, provisioning credentials, shared workspaces, extra capabilities, or published ports. Host administrators and the Docker daemon can still read its bind mounts and memory. The existing local agent's Docker socket grants equivalent host access. Use this arrangement only for trusted PoC jobs, trusted SCM revisions, and trusted operators. Restrict who can change agent settings, configure or replay jobs, or run code on either agent. A Jenkins label controls scheduling. For workload isolation, put credentialed agents on separate hosts or VMs. [Docker daemon privileges](https://docs.docker.com/engine/install/linux-postinstall/#manage-docker-as-a-non-root-user)

## 1. Build and smoke-test the image

Run from the CloudFusion repository root with Linux rootful Docker and standard UID mapping. The `jenkins` build context lets the image reuse the local agent's Debian source configuration. `Dockerfile.dockerignore` limits the context to the required files.

```bash
cd "$HOME/CloudFusion"
cloud_agent_image=cloudfusion/jenkins-cloud-agent:phase6
docker build --platform linux/amd64 -f jenkins/cloud-agent/Dockerfile \
  -t "$cloud_agent_image" jenkins &&
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
  --entrypoint /usr/local/bin/cloudfusion-cloud-agent-smoke-test "$cloud_agent_image"
```

The offline smoke test checks the Jenkins user, the expected CLI versions, and the deployment interpreter and imports. It also checks for an exposed Docker socket or client. The image build runs this same test.

## 2. Register the node and prepare credentials

In Jenkins, create a permanent node named **`cloudfusion-cloud-deploy`**, with the label **`cloudfusion-cloud-deploy`**, one executor, and remote root **`/home/jenkins/agent`**. Select **Only build jobs with label expressions matching this node** and **Launch agents by connecting it to the controller**. Keep the inbound secret from the node's launch page private. Remoting reads it via `-secret @file`. [Jenkins inbound agent documentation](https://github.com/jenkinsci/remoting/blob/master/docs/inbound-agent.md)

Use the existing deployment-only kubeconfig with `cloudfusion-eks` and `cloudfusion-oke`. The kubeconfig should embed its CA data and use the `aws` and `oci` exec commands on `PATH`. Review a private copy if the kubeconfig uses host-only executable or credential paths. Preserve the cluster URLs and TLS settings. Keep only the dedicated AWS deployment profiles and OCI signing profile. The AWS profile must resolve noninteractively and include `aws_session_token` when using temporary keys. The OCI profile's `key_file` in the staged copy must point to `/run/cloudfusion/oci-api-key.pem`. Preserve the profile names referenced by the kubeconfig, including any explicit exec arguments or environment settings. [EKS kubeconfig authentication](https://docs.aws.amazon.com/eks/latest/userguide/create-kubeconfig.html) · [OKE exec profiles](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengdownloadkubeconfigfile.htm)

In the same Bash session, stage private copies outside the repository. Supply absolute paths to the five existing, deploy-only files when prompted.

```bash
cloud_agent_dir="$HOME/.local/share/cloudfusion-cloud-deploy"
install -d -m 0700 "$cloud_agent_dir"
(
  set -euo pipefail
  set +x
  umask 077
  stage_file() {
    local name=$1 source_file
    read -r -p "Absolute source path for $name: " source_file
    test -s "$source_file"
    install -m 0600 -- "$source_file" "$cloud_agent_dir/$name"
  }
  stage_file kubeconfig
  stage_file aws-config
  stage_file aws-credentials
  stage_file oci-config
  stage_file oci-api-key.pem
  "${EDITOR:-nano}" "$cloud_agent_dir/oci-config"
  chmod 0600 "$cloud_agent_dir/oci-config"

  secret_stage=$(mktemp "$cloud_agent_dir/inbound-secret.XXXXXX")
  trap 'rm -f "$secret_stage"' EXIT
  read -r -s -p 'Jenkins inbound secret for cloudfusion-cloud-deploy: ' agent_secret
  printf '\n' >&2
  test -n "$agent_secret"
  printf '%s' "$agent_secret" > "$secret_stage"
  unset agent_secret
  mv "$secret_stage" "$cloud_agent_dir/inbound-secret"
  if [ "$(id -u)" -ne 1000 ]; then
    sudo chown 1000:1000 "$cloud_agent_dir/"{kubeconfig,aws-config,aws-credentials,oci-config,oci-api-key.pem,inbound-secret}
  fi
)
read -r -p 'AWS deployment profile [default]: ' cloud_aws_profile
read -r -p 'OCI deployment profile [DEFAULT]: ' cloud_oci_profile
```

Stop if staging fails. Mount each file read-only. The container uses a writable private home for transient CLI caches. Keep admin kubeconfigs, infrastructure keys, and Terraform state outside these mounts. When rotating a staged file, recreate only the cloud agent container so all mounts reference the current files. Refresh temporary AWS credentials before they expire.

## 3. Launch the agent

The [Jenkins evaluation setup](../../docs/jenkins-evaluation-integration.md#configure-compose-and-migrate-manually) describes `cloudfusion-jenkins-link`, the internal network where the existing controller is reachable as `jenkins-controller:8080`. If that link is absent, create it and attach the existing controller with the alias shown below. The agent also needs external egress for Git, AWS STS, OCI and the Kubernetes APIs. A separate bridge supplies the default route. The controller stays on its existing loopback host binding. [Docker network options](https://docs.docker.com/reference/cli/docker/container/run/#network-settings)

```bash
# Do this only if the internal Jenkins link has not been created.
docker network create --internal cloudfusion-jenkins-link
docker network connect --alias jenkins-controller cloudfusion-jenkins-link cloudfusion-jenkins
```

```bash
docker network inspect cloudfusion-jenkins-link --format '{{.Internal}} {{range .Containers}}{{.Name}} {{end}}'
docker network inspect cloudfusion-cloud-deploy-egress >/dev/null 2>&1 ||
  docker network create --driver bridge cloudfusion-cloud-deploy-egress

docker run -d --name cloudfusion-cloud-deploy --init --restart unless-stopped \
  --network cloudfusion-jenkins-link \
  --network name=cloudfusion-cloud-deploy-egress,gw-priority=1 \
  --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$cloud_agent_dir/inbound-secret,dst=/run/cloudfusion/inbound-secret,readonly" \
  --mount "type=bind,src=$cloud_agent_dir/kubeconfig,dst=/run/cloudfusion/kubeconfig,readonly" \
  --mount "type=bind,src=$cloud_agent_dir/aws-config,dst=/run/cloudfusion/aws-config,readonly" \
  --mount "type=bind,src=$cloud_agent_dir/aws-credentials,dst=/run/cloudfusion/aws-credentials,readonly" \
  --mount "type=bind,src=$cloud_agent_dir/oci-config,dst=/run/cloudfusion/oci-config,readonly" \
  --mount "type=bind,src=$cloud_agent_dir/oci-api-key.pem,dst=/run/cloudfusion/oci-api-key.pem,readonly" \
  --env KUBECONFIG=/run/cloudfusion/kubeconfig \
  --env AWS_CONFIG_FILE=/run/cloudfusion/aws-config \
  --env AWS_SHARED_CREDENTIALS_FILE=/run/cloudfusion/aws-credentials \
  --env "AWS_PROFILE=${cloud_aws_profile:-default}" --env AWS_EC2_METADATA_DISABLED=true \
  --env AWS_PAGER= --env AWS_CLI_AUTO_PROMPT=off \
  --env OCI_CLI_CONFIG_FILE=/run/cloudfusion/oci-config \
  --env "OCI_CLI_PROFILE=${cloud_oci_profile:-DEFAULT}" \
  "$cloud_agent_image" -url http://jenkins-controller:8080/ -webSocket \
  -name cloudfusion-cloud-deploy -workDir /home/jenkins/agent -secret @/run/cloudfusion/inbound-secret
```

## 4. Verify both contexts before enabling cloud evaluation

Confirm the node is **Online** in Jenkins and has the expected label and executor. Run the installed smoke test and read-only checks inside the container. The exact exec credential chains used by deployment are exercised by kubectl. Check that both nodes report `Ready` and `amd64`.

```bash
docker logs --tail=80 cloudfusion-cloud-deploy
docker exec cloudfusion-cloud-deploy cloudfusion-cloud-agent-smoke-test
docker exec cloudfusion-cloud-deploy kubectl config get-contexts -o name
docker exec -i cloudfusion-cloud-deploy bash -euo pipefail -s <<'BASH'
  for context in cloudfusion-eks cloudfusion-oke; do
    printf "Checking %s\n" "$context"
    test "$(kubectl --context "$context" --request-timeout=10s get --raw /readyz)" = ok
    kubectl --context "$context" --request-timeout=10s auth can-i create namespaces
    kubectl --context "$context" --request-timeout=10s auth can-i create deployments -n default
    kubectl --context "$context" --request-timeout=10s auth can-i create pods --subresource=portforward -n default
    kubectl --context "$context" --request-timeout=10s get nodes -L kubernetes.io/arch
    kubectl --context "$context" config view --minify -o json |
      jq -er '.clusters[0].cluster | select(."insecure-skip-tls-verify" != true) | .server | select(startswith("https://"))'
  done
BASH
```

If Jenkins stays offline, check the controller network alias, port, log, and the registered node name. If cloud requests fail, verify the exec profile paths and expiration, the app deployer's RBAC, and that both cluster API allowlists include the workstation's public egress IP. Keep TLS verification enabled.

After these checks, register the verified contexts and HTTPS server addresses in the trusted `jenkins/policy.json` used by Jenkins SCM checkout. Follow the [infrastructure runbook](../../docs/jenkins-infrastructure.md#5-authorize-kubernetes-and-register-real-cloud-contexts) to run a manual CLOUD build and deployment for the trusted demo, using the published build number. Check the archived `deployment-result.json` for successful AWS and OCI rows, pinned image digests, `amd64`, readiness and HTTP health. Enable backend cloud evaluation only after that succeeds. LOCAL continues to use the existing agent and Kind context.
