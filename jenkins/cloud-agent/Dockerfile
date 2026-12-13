# syntax=docker/dockerfile:1
FROM jenkins/inbound-agent:3396.ve02b_5cde31b_2-5-jdk21 AS base

USER root
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]

ENV CLOUDFUSION_AWS_CLI_VERSION=2.43.7 \
    CLOUDFUSION_OCI_CLI_VERSION=3.98.0 \
    CLOUDFUSION_KUBECTL_VERSION=v1.37.2 \
    CLOUDFUSION_HELM_VERSION=v4.3.2

COPY agent/debian.sources /etc/apt/sources.list.d/debian.sources
RUN test "$(dpkg --print-architecture)" = amd64 \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends bash ca-certificates curl git jq python3 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

FROM base AS tools

RUN apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends gpg gpg-agent unzip python3-venv
COPY cloud-agent/aws-cli-signing-key.asc cloud-agent/requirements.txt /tmp/cloudfusion/
RUN <<'BASH'
work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT
cd "$work_dir"

download() {
    curl --fail --silent --show-error --location --retry 3 \
        --proto '=https' --proto-redir '=https' --output "$1" "$2"
}
verify_sha256() {
    printf '%s  %s\n' "$1" "$2" | sha256sum --check --strict -
}

aws_url="https://awscli.amazonaws.com/awscli-exe-linux-x86_64-${CLOUDFUSION_AWS_CLI_VERSION}.zip"
download aws-cli.zip "$aws_url"
download aws-cli.zip.sig "$aws_url.sig"
export GNUPGHOME="$work_dir/gnupg"
install -d -m 0700 "$GNUPGHOME"
gpg --batch --import /tmp/cloudfusion/aws-cli-signing-key.asc
gpg --batch --verify aws-cli.zip.sig aws-cli.zip
unzip -q aws-cli.zip
mkdir links
./aws/install --install-dir /opt/aws-cli --bin-dir "$work_dir/links"

download kubectl "https://dl.k8s.io/release/${CLOUDFUSION_KUBECTL_VERSION}/bin/linux/amd64/kubectl"
verify_sha256 c04487523e7aa7d1493f7808174c899db93d7a9cf57531420cd76b9bd415f8f4 kubectl
install -m 0755 kubectl /usr/local/bin/kubectl

helm_archive="helm-${CLOUDFUSION_HELM_VERSION}-linux-amd64.tar.gz"
download "$helm_archive" "https://get.helm.sh/${helm_archive}"
verify_sha256 d1c0278d46beab79582d7e50f5b3dc206944ba8e577cde618513fd07daa53983 "$helm_archive"
tar -xzf "$helm_archive" linux-amd64/helm
install -m 0755 linux-amd64/helm /usr/local/bin/helm

python3 -m venv /opt/cloudfusion-oci
/opt/cloudfusion-oci/bin/python -m pip --isolated install --no-cache-dir --only-binary=:all: \
    --index-url https://pypi.org/simple "oci-cli==${CLOUDFUSION_OCI_CLI_VERSION}"
/opt/cloudfusion-oci/bin/python -m pip check

python3 -m venv /opt/cloudfusion-venv
/opt/cloudfusion-venv/bin/python -m pip --isolated install --no-cache-dir --only-binary=:all: \
    --index-url https://pypi.org/simple -r /tmp/cloudfusion/requirements.txt
/opt/cloudfusion-venv/bin/python -m pip check
BASH

FROM base

COPY --from=tools /opt/aws-cli /opt/aws-cli
COPY --from=tools /opt/cloudfusion-oci /opt/cloudfusion-oci
COPY --from=tools /opt/cloudfusion-venv /opt/cloudfusion-venv
COPY --from=tools /usr/local/bin/kubectl /usr/local/bin/helm /usr/local/bin/
COPY --chmod=0755 cloud-agent/smoke-test.sh /usr/local/bin/cloudfusion-cloud-agent-smoke-test

RUN ln -s /opt/aws-cli/v2/current/bin/aws /usr/local/bin/aws \
    && ln -s /opt/cloudfusion-oci/bin/oci /usr/local/bin/oci \
    && ln -s /opt/cloudfusion-venv /home/jenkins/agent/cloudfusion-venv \
    && install -d -m 0755 /run/cloudfusion

USER jenkins
WORKDIR /home/jenkins/agent
RUN --network=none cloudfusion-cloud-agent-smoke-test
