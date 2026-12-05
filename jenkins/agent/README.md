# CloudFusion Jenkins agent

This image runs the existing inbound node `cloudfusion-agent` with the official Jenkins entrypoint and the unprivileged `jenkins` user (UID and GID 1000). The node already has label `cloudfusion-local`, one executor, and remote root `/home/jenkins/agent`. The agent connects to the existing controller over WebSocket on port 8080. It uses the host Docker engine and the existing Kind clusters. The controller container and its storage are separate. [Jenkins inbound agent image](https://github.com/jenkinsci/docker-agents/blob/master/README_inbound-agent.md)

## Tool versions

| Component | Version and source |
| --- | --- |
| Jenkins inbound agent and Java | `3396.ve02b_5cde31b_2-5-jdk21`, official Linux image with Java 21 and Debian Trixie |
| Docker CLI | `29.10.1`, Docker's Linux amd64 CLI archive |
| Docker Buildx | `v0.38.2`, official Buildx release |
| kubectl | `v1.37.2` by default for the local Kubernetes v1.37 clusters, official Linux amd64 build |
| Helm | `v4.3.2`, official Helm release |
| Terraform | `1.16.7`, HashiCorp release |
| Python 3.13, pip, venv, Git, Bash, curl, jq, CA certificates | Debian Trixie packages from the signed archive snapshot at `2026-12-02T00:00:00Z` |

The build verifies the five downloaded tool artifacts with SHA-256. The default kubectl Linux amd64 checksum is pinned in the Dockerfile. An explicit kubectl version override uses the checksum file for that release. Debian package versions resolve from the dated archives and are printed by the smoke test. The snapshot sources allow expired date metadata so the pinned archives remain usable, while APT still validates Debian signatures. Update the pins and snapshot deliberately when taking security updates. The recipe retains the CLI binaries and installed packages and cleans up download archives and APT caches. [kubectl binary](https://dl.k8s.io/release/v1.37.2/bin/linux/amd64/kubectl) · [Published SHA-256](https://dl.k8s.io/release/v1.37.2/bin/linux/amd64/kubectl.sha256) · [Debian snapshots](https://snapshot.debian.org/)

## Check the host and build

Run from the CloudFusion repository root on the Ubuntu amd64 host, using its local, rootful Docker engine. The host-network and file-ownership setup assumes standard UID mapping.

```bash
cd "$HOME/CloudFusion"
docker version
docker system df
curl -fsS -o /dev/null http://127.0.0.1:8080/login
kubectl --context kind-cloudfusion-aws-test version
kubectl --context kind-cloudfusion-oci version
```

The default kubectl `v1.37.2` matches the local Kind clusters' v1.37 minor. For other clusters, choose an exact kubectl patch within one minor of both servers and pass it as `--build-arg KUBECTL_VERSION=v1.x.y`. Also check Helm's support matrix for both servers. If their versions have no supported shared kubectl minor, use separately tagged agent builds for the corresponding environments. Docker negotiates an API version with the existing daemon. [kubectl version skew](https://kubernetes.io/releases/version-skew-policy/#kubectl) · [Helm version skew](https://helm.sh/docs/topics/version_skew/) · [Docker API negotiation](https://docs.docker.com/reference/cli/docker/version/#api-version-and-version-negotiation)

```bash
agent_image=cloudfusion/jenkins-agent:task29
docker build --platform linux/amd64 --tag "$agent_image" jenkins/agent &&
docker run --rm --network none "$agent_image" cloudfusion-agent-smoke-test
```

The smoke test verifies Java and the pinned CLI versions, reports the Debian packages, and creates a temporary Python virtual environment with pip. It reads kubectl's client version without contacting a cluster and expects `v1.37.2` for the default image. The test also runs during the build and needs no Docker socket, kubeconfig, controller connection, or network access.

## Prepare runtime files outside the repository

Use a private host directory. The example exports the two existing Kind kubeconfigs, keeps their loopback endpoints and CA data, and merges them into one self-contained config. Kind exports carry administrative access, so use them only for these trusted local test clusters. For a shared or production cluster, provision a separate identity with task-scoped Kubernetes permissions.

```bash
agent_dir="$HOME/.local/share/cloudfusion-jenkins-agent"
install -d -m 0700 "$agent_dir"
(
  set -euo pipefail
  umask 077
  kube_stage=$(mktemp -d "$agent_dir/kubeconfig.XXXXXX")
  trap 'rm -rf "$kube_stage"' EXIT

  kind get kubeconfig --name cloudfusion-aws-test > "$kube_stage/aws"
  kind get kubeconfig --name cloudfusion-oci > "$kube_stage/oci"
  KUBECONFIG="$kube_stage/aws:$kube_stage/oci" kubectl config view --raw --flatten \
    > "$kube_stage/merged"
  mv "$kube_stage/merged" "$agent_dir/kubeconfig"
)
```

On the existing node's launch page, read the inbound secret locally. Use the private prompt below in your terminal to write it without echoing the value. The agent reads it using Remoting's `@file` option, so Docker command arguments and environment variables contain only the file path. [Jenkins Remoting inbound authentication](https://github.com/jenkinsci/remoting/blob/master/docs/inbound-agent.md#the--argument-annotation)

```bash
(
  set -eu
  set +x
  umask 077
  secret_stage=$(mktemp "$agent_dir/inbound-secret.XXXXXX")
  trap 'rm -f "$secret_stage"' EXIT
  read -r -s -p 'Inbound secret for cloudfusion-agent: ' agent_secret
  printf '\n' >&2
  test -n "$agent_secret"
  printf '%s' "$agent_secret" > "$secret_stage"
  unset agent_secret
  mv "$secret_stage" "$agent_dir/inbound-secret"
)
chmod 0600 "$agent_dir/inbound-secret" "$agent_dir/kubeconfig"
if [ "$(id -u)" -ne 1000 ]; then
  sudo chown 1000:1000 "$agent_dir/inbound-secret" "$agent_dir/kubeconfig"
fi
```

Keep these files out of source control, logs, image build arguments, and job artifacts. The agent mounts each file read-only. If a file is replaced or a Kind cluster is recreated, refresh the affected credentials and recreate only the agent container so the mounts point to the current files.

## Networking and Docker permissions

Use Linux host networking so `127.0.0.1` inside the agent reaches the host's published Jenkins endpoint and both existing Kind API server endpoints. This preserves each kubeconfig's original hostname or IP and TLS identity. Keep certificate authority data and endpoint verification enabled. A bridge container's loopback would point to itself, and a host gateway alias alone would not reach APIs published only on the host's loopback. Host networking shares the host network namespace and gives the agent access to local services. It requires no published ports on the agent. [Docker host networking](https://docs.docker.com/engine/network/drivers/host/)

The socket's numeric group can differ between hosts. Read it from the socket and add it as a supplementary group at startup. The following assumes the standard rootful Unix socket with group read/write access.

```bash
docker_socket=/var/run/docker.sock
test -S "$docker_socket" && stat -Lc '%A %U:%G (%u:%g) %n' "$docker_socket"
socket_gid=$(stat -Lc '%g' "$docker_socket")
```

**Treat Docker socket access as host-root access.** Jobs can use the daemon to start privileged containers or mount host files. Run only trusted repositories and Jenkins jobs on `cloudfusion-local`. Keep the socket's existing restricted permissions and never grant this agent to untrusted pull requests. Running the agent as a non-root user and using read-only credential mounts do not reduce the authority granted by the socket. [Docker group privileges](https://docs.docker.com/engine/install/linux-postinstall/#manage-docker-as-a-non-root-user)

## Start and verify the agent

Use the variables from the preceding sections in the same shell. Start this container only when the pre-registered Jenkins node has no other agent process connected. Docker creates the two named agent-only volumes on first use. The work volume persists workspace data and the state volume keeps the official image's agent home separate from the controller.

```bash
docker run -d --name cloudfusion-agent --init --restart unless-stopped \
  --network host --group-add "$socket_gid" \
  --mount "type=bind,src=$docker_socket,dst=/var/run/docker.sock" \
  --mount "type=bind,src=$agent_dir/inbound-secret,dst=/run/cloudfusion/inbound-secret,readonly" \
  --mount "type=bind,src=$agent_dir/kubeconfig,dst=/run/cloudfusion/kubeconfig,readonly" \
  --mount type=volume,src=cloudfusion-agent-work,dst=/home/jenkins/agent \
  --mount type=volume,src=cloudfusion-agent-state,dst=/home/jenkins/.jenkins \
  --env DOCKER_HOST=unix:///var/run/docker.sock \
  --env KUBECONFIG=/run/cloudfusion/kubeconfig \
  "$agent_image" -url http://127.0.0.1:8080/ -webSocket \
  -name cloudfusion-agent -workDir /home/jenkins/agent -secret @/run/cloudfusion/inbound-secret
```

```bash
docker logs --tail=100 cloudfusion-agent
docker exec cloudfusion-agent cloudfusion-agent-smoke-test
docker exec cloudfusion-agent docker version
docker exec cloudfusion-agent docker buildx ls
docker exec cloudfusion-agent kubectl --context kind-cloudfusion-aws-test --request-timeout=10s version
docker exec cloudfusion-agent kubectl --context kind-cloudfusion-oci --request-timeout=10s version
```

Confirm the node is **Online** in Jenkins and shows the expected label and one executor. Check the Docker server output and both Kubernetes server versions. If Docker reports permission denied, compare the socket's group with `docker exec cloudfusion-agent id`. If a Kind request fails, confirm the exported endpoint still matches the running cluster and that the CA and client credentials belong to it. If Jenkins fails to connect, review its node launch settings and the agent log for a WebSocket connection or Remoting compatibility error. Keep the controller on its existing container and volume.
