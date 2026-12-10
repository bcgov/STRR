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

Optional resources preserve existing differences: only DEV has an email DLQ receiver; TEST and
sandbox have no response callback subscription configured here. TEST Eventarc is
not configured. Sandbox/PROD trigger names are identified from their existing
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
The [SRE binding](https://github.com/bcgov/bcregistry-sre/blob/main/gcp/terraform/_config_project_other.auto.tfvars)
trusts the GitHub subject `repo:bcgov/STRR:environment:dev`. That subject
identifies the application environment and contains no branch restriction.

Before any live DEV run:

1. Create the GitHub environment `terraform-dev` and allow deployments only
   from the branch `main`. Keep the application `dev` environment available to
   feature branches.
2. In SRE, replace the service account's `dev` subject binding with
   `repo:bcgov/STRR:environment:terraform-dev`. Verify that the old binding is
   gone and that only protected `main` can enter the new environment. Switching
   the workflow alone cannot restrict who can use the service account.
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
