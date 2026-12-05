#!/usr/bin/env bash
set -euo pipefail

require_version() {
    local tool=$1 expected=$2 actual=$3
    if [[ "$actual" != "$expected" ]]; then
        printf '%s: expected %s, got %s\n' "$tool" "$expected" "$actual" >&2
        return 1
    fi
    printf '%s %s\n' "$tool" "$actual"
}

test "$(id -un)" = jenkins
test "$(id -u)" -ne 0
test -w /home/jenkins/agent
test -s /etc/ssl/certs/ca-certificates.crt
test -s /usr/share/jenkins/agent.jar

java_version=$(java -version 2>&1)
[[ "$java_version" =~ version\ \"21([.\"]) ]]
printf '%s\n' "$java_version"
git --version
bash --version | sed -n '1p'
curl --version | sed -n '1p'
jq --version
python3 --version
python3 -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 13))'
python3 -m pip --version
dpkg-query -W bash ca-certificates curl git jq python3 python3-pip python3-venv

read -r _ _ docker_version _ <<< "$(docker --version)"
require_version Docker "$CLOUDFUSION_DOCKER_VERSION" "${docker_version%,}"

read -r _ buildx_version _ <<< "$(docker buildx version)"
require_version Buildx "$CLOUDFUSION_BUILDX_VERSION" "$buildx_version"

kubectl_version=$(kubectl version --client -o json | jq -er '.clientVersion.gitVersion | strings | select(length > 0)')
require_version kubectl "$CLOUDFUSION_KUBECTL_VERSION" "$kubectl_version"

helm_version=$(helm version --template '{{ .Version }}')
require_version Helm "$CLOUDFUSION_HELM_VERSION" "${helm_version%%+*}"

terraform_version=$(CHECKPOINT_DISABLE=1 terraform version -json | jq -er '.terraform_version')
require_version Terraform "$CLOUDFUSION_TERRAFORM_VERSION" "$terraform_version"

venv_check=$(mktemp -d)
trap 'rm -rf "$venv_check"' EXIT
python3 -m venv "$venv_check"
"$venv_check/bin/python" -m pip --version
printf 'Jenkins agent tool checks passed.\n'
