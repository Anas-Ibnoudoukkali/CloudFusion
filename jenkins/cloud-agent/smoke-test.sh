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
test -s /usr/share/jenkins/agent.jar
test -s /etc/ssl/certs/ca-certificates.crt
test ! -S /var/run/docker.sock
test -z "${DOCKER_HOST:-}"
if command -v docker >/dev/null; then
    printf 'Docker CLI is present on the cloud deployment agent\n' >&2
    exit 1
fi

java_version=$(java -version 2>&1)
[[ "$java_version" =~ version\ \"21([.\"]) ]]
git --version

read -r aws_version _ <<< "$(aws --version 2>&1)"
require_version 'AWS CLI' "$CLOUDFUSION_AWS_CLI_VERSION" "${aws_version#aws-cli/}"
require_version 'OCI CLI' "$CLOUDFUSION_OCI_CLI_VERSION" "$(oci --version)"
kubectl_version=$(kubectl version --client -o json | jq -er '.clientVersion.gitVersion')
require_version kubectl "$CLOUDFUSION_KUBECTL_VERSION" "$kubectl_version"
helm_version=$(helm version --template '{{ .Version }}')
require_version Helm "$CLOUDFUSION_HELM_VERSION" "${helm_version%%+*}"

/home/jenkins/agent/cloudfusion-venv/bin/python -I -B - <<'PY'
import sys

import pydantic
import yaml

if sys.version_info[:2] != (3, 13) or sys.prefix == sys.base_prefix:
    raise SystemExit("The deployment pipeline requires the Python 3.13 virtual environment")
if pydantic.__version__.split(".", 1)[0] != "2":
    raise SystemExit("The deployment pipeline requires Pydantic 2")
print(f"Python {sys.version.split()[0]}, Pydantic {pydantic.__version__}, PyYAML {yaml.__version__}")
PY
printf 'Cloud deployment agent tool checks passed.\n'
