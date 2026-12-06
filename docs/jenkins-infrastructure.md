# Task 33 · Infrastructure CI/CD

The Jenkins `cloudfusion-infrastructure` job coordinates Terraform on `cloudfusion-local`. Jenkins checks out the trusted CloudFusion repository, selects a root, binds credentials, gates changes, and archives non-sensitive results. Terraform initializes and locks the remote state, validates configuration, computes changes, and executes an approved saved plan. Application build and deployment remain separate jobs.

**Current status.** Both provider roots are placeholders. The job stops in preflight with a missing configuration error, before binding credentials or starting Terraform. Cloud modules, state buckets, and IAM policies are Phase 6 work.

## Parameters and provider mapping

| Parameter | Values | Behavior |
| --- | --- | --- |
| `TARGET_PROVIDER` | `AWS`, `OCI` | Selects the checked-in operator mapping. |
| `INFRA_ACTION` | `plan`, `apply`, `destroy` | Plans only, plans and waits for apply approval, or prepares a destroy plan and waits for separate confirmation. |

| Provider | Terraform root | State backend |
| --- | --- | --- |
| AWS | `infrastructure/terraform/aws` | S3 with native lockfiles and encryption |
| OCI | `infrastructure/terraform/oci` | OCI Object Storage with native locking |

The operator maintains [the mapping](../jenkins/infrastructure-policy.json) in protected SCM. This version uses one state per root and Terraform's `default` workspace. It accepts no build parameters for filesystem paths, workspace, backend overrides, credentials, flags, or commands. Roots and copied module files must stay beneath `infrastructure/terraform`. Use vetted module sources and commit each root's provider lockfile.

## Plan, approval, and execution

1. Preflight checks the root, committed lockfile and dedicated `backend.tf.json`, then copies the Terraform tree to a per-run, permission-restricted directory outside the Jenkins workspace. The job runs `init -lockfile=readonly`, checks the initialized remote backend, validates the configuration, then saves a plan.
2. Plan mode archives the review summary and stops. The summary shows the provider, action, SCM commit, plan SHA-256, and resource action counts. A later apply build must create and approve its own plan.
3. Apply mode waits up to 15 minutes for `cloudfusion-infra-apply`. Review the summary for deletions and replacements as well as creates and updates. The summary intentionally omits addresses and attribute values. If it is insufficient to approve the change, abort and review the proposed configuration and plan through your approved private operator workflow.
4. Destroy mode saves a `terraform plan -destroy` plan. Only `cloudfusion-infra-destroy` can authorize it, and the approver must type `DESTROY AWS` or `DESTROY OCI` exactly. This targets all Terraform-managed resources in the selected state.
5. The helper compares the saved file's digest with the digest displayed in Jenkins and checks the approval identity. It executes the saved plan with `terraform apply <saved-plan>` for both modes. It never regenerates a plan after approval. Apply and destroy both use Terraform's backend locking. [Terraform saved-plan mode](https://developer.hashicorp.com/terraform/cli/commands/apply#saved-plan-mode)

The single job serializes all builds, including while an approval is pending. Terraform waits for a state lock during operations for up to 60 seconds. Other clients may change state while Jenkins awaits approval. Terraform rejects stale plans, which require a fresh run and approval. Avoid parallel jobs pointed at the same state, and keep Terraform locking enabled for all other clients. [Terraform state locking](https://developer.hashicorp.com/terraform/language/state/locking)

## Credentials and future remote state

Configure only the selected provider's Jenkins credentials when that target is ready. Scope them to infrastructure. The job binds them around Terraform steps and releases them during manual approval.

| Jenkins credential ID | Type | Future contents |
| --- | --- | --- |
| `cloudfusion-aws-credentials` | Secret file | Shared AWS credentials INI with a `[default]` profile. Use least-privilege, short-lived credentials where available. |
| `cloudfusion-oci-tenancy-ocid` | Secret text | Tenancy OCID |
| `cloudfusion-oci-user-ocid` | Secret text | API signing user OCID |
| `cloudfusion-oci-fingerprint` | Secret text | API signing key fingerprint |
| `cloudfusion-oci-api-key` | Secret file | API signing PEM key for the selected OCI identity |

AWS authentication uses the bound shared credentials file. OCI authentication uses the bound key and identity environment variables. Keep provider secrets outside SCM and backend configuration, and use the native cloud credential environment or SDK mechanisms. Align provider region and account or compartment with the operator's reviewed state target. Prefer workload identity where the future runner supports it. Confirm the backend and provider permissions in a disposable environment before granting production access. [AWS Terraform backend](https://developer.hashicorp.com/terraform/language/backend/s3) · [OCI provider authentication](https://docs.oracle.com/en-us/iaas/Content/dev/terraform/configuring.htm)

Bootstrap state storage separately. Give each environment a deliberate bucket/key mapping. Turn on bucket versioning and encryption, restrict state and lock-object access, and secure backups. The future root must declare its backend in a dedicated `backend.tf.json`. For example, the shapes below contain placeholders:

```json
{"terraform":{"backend":{"s3":{"bucket":"YOUR_STATE_BUCKET","key":"eks/nonproduction.tfstate","region":"us-east-1","use_lockfile":true,"encrypt":true}}}}
```

```json
{"terraform":{"backend":{"oci":{"bucket":"YOUR_STATE_BUCKET","namespace":"YOUR_OBJECT_STORAGE_NAMESPACE","key":"oke/nonproduction.tfstate","region":"us-ashburn-1"}}}}
```

AWS S3 must have native lockfiles enabled. OCI Object Storage creates a lock object through its native backend. Grant the pipeline only the state and lock permissions it needs. Terraform plans and state can contain sensitive values. The pipeline archives neither, and it omits raw Terraform output. It removes the private run directory after execution and retains only any emergency local state in a separate protected directory. Handle recovery state as a secret. If the agent is lost or a write fails during apply, inspect state and infrastructure before retrying. Terraform does not automatically reverse a partial apply. Never force-unlock a lock until the original writer is confirmed stopped. [S3 locking](https://developer.hashicorp.com/terraform/language/backend/s3#state-locking) · [OCI locking](https://developer.hashicorp.com/terraform/language/backend/oci#state-locking) · [Terraform state recovery](https://developer.hashicorp.com/terraform/language/state/backends)

## Create and validate the Jenkins job manually

1. Update the trusted CloudFusion SCM ref used by Jenkins. In Jenkins, choose **New Item → Pipeline**, name it `cloudfusion-infrastructure`, select **Pipeline script from SCM → Git**, and set the script path to `jenkins/pipelines/infrastructure.Jenkinsfile`. It uses the existing agent and Python standard library. Jenkins needs Declarative Pipeline, Git, Credentials Binding, and Pipeline Input Step.
2. Before allowing apply or destroy, enable Jenkins authentication and restrict job configuration, Replay, and SCM write access to trusted administrators. Make the `cloudfusion-infra-apply` and `cloudfusion-infra-destroy` groups available through the Jenkins security realm. For a local realm without groups, configure the two `submitter` lists in the trusted Jenkinsfile with authorized Jenkins user IDs. Jenkins administrators can respond regardless of the submitter list. [Jenkins Input Step permissions](https://www.jenkins.io/doc/pipeline/steps/pipeline-input-step/)
3. **Now**, run `TARGET_PROVIDER=AWS`, `INFRA_ACTION=plan`. Expect preflight to fail before credentials or Terraform. Repeat with OCI. Inspect the archived `artifacts/infrastructure-result.json` for the provider, action, stage, and clear failure. If the job initially shows **Build Now**, run it once to register the Declarative parameters.
4. **After Phase 6 configuration exists**, start with `plan` in a disposable environment. Compare the review summary to the protected SCM change and check state isolation. Run `apply`, abort the approval once to verify safety, then rerun and approve the fresh digest with an authorized account. Verify the reported outcome against the actual remote state. Confirm that a second build queues while the first waits for approval.
5. **To test destroy**, use only that disposable state. Run `destroy` and reject or mistype the confirmation once. Verify execution does not start. With a fresh run, confirm the intended provider and digest and type the matching phrase with a destroy-authorized account. Verify the result and state using the cloud team's approved verification process.

Run the isolated software tests from the repository root:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:jenkins/scripts \
  backend/.venv/bin/python -m pytest -q -p no:cacheprovider jenkins/tests/test_infrastructure.py
```
