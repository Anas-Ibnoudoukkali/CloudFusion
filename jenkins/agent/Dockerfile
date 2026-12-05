# syntax=docker/dockerfile:1
FROM jenkins/inbound-agent:3396.ve02b_5cde31b_2-5-jdk21

USER root
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]

ARG KUBECTL_VERSION=v1.37.2
ENV CLOUDFUSION_KUBECTL_VERSION=${KUBECTL_VERSION} \
    CLOUDFUSION_DOCKER_VERSION=29.10.1 \
    CLOUDFUSION_BUILDX_VERSION=v0.38.2 \
    CLOUDFUSION_HELM_VERSION=v4.3.2 \
    CLOUDFUSION_TERRAFORM_VERSION=1.16.7

COPY debian.sources /etc/apt/sources.list.d/debian.sources
RUN <<'BASH'
test "$(dpkg --print-architecture)" = amd64
apt-get -o Acquire::Retries=3 update
apt-get install -y --no-install-recommends \
    bash ca-certificates curl git jq python3 python3-pip python3-venv
apt-get clean
rm -rf /var/lib/apt/lists/*
BASH

RUN <<'BASH'
work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT
cd "$work_dir"

download() {
    curl --fail --silent --show-error --location --retry 3 \
        --proto '=https' --proto-redir '=https' --output "$1" "$2"
}
verify() {
    printf '%s  %s\n' "$1" "$2" | sha256sum --check --strict -
}

docker_archive="docker-cli_${CLOUDFUSION_DOCKER_VERSION}.tgz"
docker_url="https://download.docker.com/linux/static/stable/x86_64/${docker_archive}"
download "$docker_archive" "$docker_url"
download docker.sha256 "${docker_url}.sha256"
verify "$(awk 'NR == 1 { print $1 }' docker.sha256)" "$docker_archive"
mkdir docker-cli
tar -xzf "$docker_archive" -C docker-cli
docker_binary=$(find docker-cli -type f -name docker -print -quit)
test -n "$docker_binary"
install -m 0755 "$docker_binary" /usr/local/bin/docker

buildx_file="buildx-${CLOUDFUSION_BUILDX_VERSION}.linux-amd64"
download "$buildx_file" "https://github.com/docker/buildx/releases/download/${CLOUDFUSION_BUILDX_VERSION}/${buildx_file}"
# SHA-256 from the Docker Official Image build recipe for Buildx on amd64.
verify 7992ec09413b80ff57ba4e081f56fc833d7bac1d5e71143c6c809e7e6065f6d6 "$buildx_file"
install -D -m 0755 "$buildx_file" /usr/local/libexec/docker/cli-plugins/docker-buildx

[[ "$CLOUDFUSION_KUBECTL_VERSION" =~ ^v1\.[0-9]+\.[0-9]+$ ]]
kubectl_url="https://dl.k8s.io/release/${CLOUDFUSION_KUBECTL_VERSION}/bin/linux/amd64/kubectl"
download kubectl "$kubectl_url"
if [[ "$CLOUDFUSION_KUBECTL_VERSION" == v1.37.2 ]]; then
    # SHA-256 from the official v1.37.2 Linux amd64 kubectl checksum file.
    kubectl_sha256=c04487523e7aa7d1493f7808174c899db93d7a9cf57531420cd76b9bd415f8f4
else
    download kubectl.sha256 "${kubectl_url}.sha256"
    kubectl_sha256=$(cat kubectl.sha256)
fi
verify "$kubectl_sha256" kubectl
install -m 0755 kubectl /usr/local/bin/kubectl

helm_archive="helm-${CLOUDFUSION_HELM_VERSION}-linux-amd64.tar.gz"
download "$helm_archive" "https://get.helm.sh/${helm_archive}"
# SHA-256 from the Helm release page for Linux amd64.
verify d1c0278d46beab79582d7e50f5b3dc206944ba8e577cde618513fd07daa53983 "$helm_archive"
tar -xzf "$helm_archive" linux-amd64/helm
install -m 0755 linux-amd64/helm /usr/local/bin/helm

terraform_archive="terraform_${CLOUDFUSION_TERRAFORM_VERSION}_linux_amd64.zip"
download "$terraform_archive" "https://releases.hashicorp.com/terraform/${CLOUDFUSION_TERRAFORM_VERSION}/${terraform_archive}"
# SHA-256 from the HashiCorp release checksum manifest for Linux amd64.
verify 5454efcf7fc87f0c2113111b9a5c7182f0ca1c6f0f23a1e110a50770a8fe473b "$terraform_archive"
python3 -m zipfile -e "$terraform_archive" terraform-bin
install -m 0755 terraform-bin/terraform /usr/local/bin/terraform
BASH

COPY --chmod=0755 smoke-test.sh /usr/local/bin/cloudfusion-agent-smoke-test

USER jenkins
WORKDIR /home/jenkins/agent
RUN cloudfusion-agent-smoke-test
