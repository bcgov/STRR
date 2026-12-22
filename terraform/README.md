# STRR infrastructure

API uploads, email and bulk validation use three Terraform roots. CI runs Terraform
1.10.5. The roots allow Google provider 6.x, and their lock files select 6.50.0. Existing names and delivery settings
come from the [environment configuration](https://github.com/bcgov/STRR/tree/main/terraform/environments).

| Target | Project | State owner | Configured roots |
| --- | --- | --- | --- |
| DEV | `bcrbk9-dev` | `dev` | api, email, validation |
| TEST | `bcrbk9-test` | `test` | api, email, validation |
| UAT | `bcrbk9-test` | `test` (api), `uat` (email) | api, email |
| Sandbox | `bcrbk9-tools` | `sandbox` | validation |
| PROD | `bcrbk9-prod` | `prod` | api, email, validation |

The roots stay together under `terraform/` because the batch job and listener share resources.
An infrastructure-only change can run Terraform without rebuilding the applications.

State stays in `strr-tools-terraform-state`, under `strr/<owner>/<root>`.
Existing DEV prefixes are unchanged. UAT uses TEST's document bucket, so both API targets use the same state and lock.
UAT email has its own topics, subscription and service in the TEST project.
It uses a separate state at `strr/uat/email`. UAT's unconfigured batch resources and
sandbox's unconfigured document/email resources are not provisioned here.

Only DEV has an email DLQ receiver. Only PROD has a batch response callback
subscription to import. TEST has no Eventarc trigger.
Sandbox/PROD trigger names are identified from their existing
Eventarc transport topics; confirm their full trigger settings in a live plan
before adoption. Eventarc retains ownership of its generated transport resources.
Runtime identities, project IAM and dedicated log buckets remain under SRE ownership.

## Deployment and rollout

[STRR Terraform](https://github.com/bcgov/STRR/blob/main/.github/workflows/strr-terraform.yaml)
accepts a target and root for manual plan, bootstrap or apply from protected
`main`. Pull requests run the offline checks below. Apply uses the same saved
plan that passed the safety check, then verifies a no-change plan.

Automatic Terraform is off when `STRR_TERRAFORM_ENVIRONMENTS` is unset or
`[]`. Leave DEV out of that repository variable until all three roots are
bootstrapped and verified. Then set it to `["dev"]`. From then on, merging an
approved Terraform change applies all three DEV roots. Application CD runs its
root first for enabled targets on protected `main`. A failed Terraform run
blocks that deployment. Add each additional target after its own verification.

### Google Cloud authentication

The Terraform identity is `sa-strr-infra@bcrbk9-tools.iam.gserviceaccount.com`.
[SRE #431](https://github.com/bcgov/bcregistry-sre/pull/431) switched DEV access to
`repo:bcgov/STRR:environment:terraform-dev`.

Before a live DEV run, verify the following.

1. Only protected `main` can deploy to the GitHub environment `terraform-dev`.
   Feature branches can still deploy applications to `dev`.
2. The [SRE binding](https://github.com/bcgov/bcregistry-sre/blob/main/gcp/terraform/_config_project_other.auto.tfvars)
   grants the Terraform identity to `terraform-dev`. Confirm the live policy no longer
   includes the `repo:bcgov/STRR:environment:dev` binding. That binding would
   let feature branches use the Terraform identity.
3. Before granting access for another target, verify a main-only restriction
   on its Google Cloud trust or GitHub environment. Keep the existing
   required reviewers on the `prod` environment.

## First adoption

1. Confirm no other Terraform state owns the selected resources. Check the
   dedicated log destination and writer access using the
   [bucket setup](https://github.com/bcgov/STRR/blob/main/terraform/bucket-security.md),
   substituting the selected environment's configured log bucket. Confirm
   environment-specific routing against a live plan before bootstrap.
2. After review and merge, run `STRR Terraform` from protected `main`, selecting
   the target, root and `bootstrap`. Repeat for each configured root. Adopt the shared TEST/UAT
   document bucket once. Adopt UAT email separately.
3. Bootstrap imports missing resources into state without changing them, then
   replans. Only bucket logging, versioning and lifecycle updates are allowed;
   other resources must be unchanged. A failed import stops before apply and can
   be retried without discarding imported state. Ordinary apply stops on pending imports.
4. Verify log delivery, version recovery and application behavior with fresh
   synthetic files before adding the target to `STRR_TERRAFORM_ENVIRONMENTS`. A no-change
   plan proves configuration convergence, not runtime behavior.

After all configured roots are adopted and verified, remove the temporary
`bootstrap` choice, validation branch, import step, bootstrap-only policy/tests
and these first-adoption instructions. Keep normal plan/apply and resource
configuration. Import blocks may remain; they are inert for resources already
in state. The moved blocks preserve previously adopted DEV resource addresses.

## Local checks

```bash
terraform fmt -check -diff -recursive terraform
for stack in api email validation; do
  terraform -chdir="terraform/$stack" init -backend=false -input=false -lockfile=readonly
  terraform -chdir="terraform/$stack" validate
  terraform -chdir="terraform/$stack" test
done
# Use a virtual environment with PyYAML==6.0.2 installed.
python3 -m unittest discover -s tests/workflows -v
```

PR checks use mocked providers without cloud credentials. They check shared state, which
environments each root supports, and what Terraform can import or change. Verify
workflow access and application behavior in each target.
