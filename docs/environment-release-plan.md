# Environment and release plan

This plan covers catalog isolation, code delivery, and model registration. All
items below are **planned** unless marked otherwise. Dev deployments remain manual;
QA and production deliveries are being automated.

Dev, QA and prod catalogs and jobs are deployed. QA has read production Gold
data and registered a candidate. GitHub release automation and promotion are implemented locally, pending the
configuration and end-to-end checks below. Full environment isolation checks are pending.

## 1. Environments and data access

| Environment | Proposed catalog | Read | Write | Runs |
| --- | --- | --- | --- | --- |
| Dev | `eu_electricity_forecast` | Dev, or selected production data | Dev only | Developer's manual runs |
| QA | `eu_electricity_forecast_qa` | QA, or selected production data | QA only | CI tests and stakeholder review |
| Prod | `eu_electricity_forecast_prod` | Prod only | Prod only | Production jobs |

Each target configures `landing`, `bronze`, `silver`, `gold`, and `ml_models`
schemas. Dev retains its existing `eu_electricity_forecast` catalog and volume.
QA and prod use separate catalogs. Create each catalog before its first bundle
deployment.

~~~mermaid
flowchart LR
    PROD[(Prod data)] -->|Read only, if allowed| DEV[Dev jobs]
    PROD -->|Read only, if allowed| QA[QA jobs]
    DEV --> DEVOUT[(Dev catalog)]
    QA --> QAOUT[(QA catalog)]
    PROD --> PJ[Prod jobs] --> PROD
~~~

For data transformations and training, configure an **input catalog** and an
**output catalog**. Dev and
QA can select their own catalog or an allowed prod source; output remains fixed
to their environment. Prod uses prod for both. Define inputs per stage: for
example, a QA Silver transformation may read prod Bronze but writes QA Silver.
An ingestion run that fetches ENTSO-E data writes to QA landing, not prod landing.

The bundle grants the developer read access to QA data and model objects for
review. QA application jobs run as the QA service principal, and production jobs
run as the prod service principal. Deploy QA and
prod with profiles authenticated as those respective principals. The catalog
provisioning notebook rejects a different deployment identity. Prod schema
grants give dev and QA read access and prod write access. These grants alone do
not prove isolation: the catalog creator owns it, and effective access can also
come from ownership, administrative roles, or inherited grants. In particular,
`pdemeulenaer@gmail.com` is a workspace admin and can change permissions. Test
effective permissions with each actual identity; strict isolation requires a
non-admin dev identity. Check ownership explicitly if a catalog already exists. Prod jobs write only to prod. Checkpoint and
schema-tracking paths, landing files, quarantine, model output, and temporary
objects must also use the output environment. Test denied writes to prod. Avoid
concurrent dev jobs overwriting the same tables by isolating or coordinating
runs. Limit access to sensitive production data where applicable.

Add `dev`, `qa`, and `prod` bundle targets with distinct deployment state and
job names. Dev uses development mode; QA and prod use stable shared deployments
and service identities. QA ingestion is paused; production ingestion runs hourly.
Start QA tests explicitly. Configure stable service identities before automation.
### Catalog setup and deployments

Create the QA or prod catalog once before the first bundle deployment:

~~~mermaid
flowchart LR
    A[Create catalog once] --> B[Deploy bundle]
    B --> C[Schemas, volume and jobs]
    C --> D[Run catalog grants job when needed]
~~~

1. In Catalog Explorer, create the environment catalog with **Default Storage**.
   QA uses `eu_electricity_forecast_qa`; prod uses `eu_electricity_forecast_prod`.
   Set the catalog owner to the corresponding QA or prod service principal. If an
   administrator creates it, transfer ownership to that principal before deployment.
   Check that the principal can use the workspace and serverless compute.
2. Deploy with the corresponding service principal profile. The catalog must
   already exist; the bundle creates and manages the schemas and landing volume.
3. Run the catalog job once to grant access to the configured principals:

    ```bash
    databricks bundle run provision_catalog -t qa --profile qa
    # For production:
    databricks bundle run provision_catalog -t prod --profile prod
    ```

Later deployments do not run this job. Run it again when catalog access grants
need to be applied. It adds `USE CATALOG`; it does not revoke old grants. Schema
grants remain bundle-managed. Review ownership and effective permissions,
including inherited access, separately.

The QA and prod catalogs already exist. Before deploying the change that removes
the automatic run, inspect `databricks bundle plan` and confirm no schema or
volume is deleted or recreated. Catalogs created through default storage are not
owned by the bundle. See [Databricks default storage](https://docs.databricks.com/aws/en/storage/default-storage).

## 2. Branches and delivery

~~~mermaid
flowchart TB
    subgraph FEATURE["Feature work"]
        direction LR
        DEVELOP1["develop · long-lived"] -->|branch| BRANCH["feature branch · short-lived"]
        BRANCH -->|PR to develop| CI["CI + code review"]
        CI -->|merge| DEVELOP2[develop]
    end
    subgraph RELEASE["Release"]
        direction LR
        PR["PR: develop → main"] --> QA["CI + deploy and test in QA"]
        QA --> REVIEW["Stakeholder review"]
        REVIEW -->|merge| MAIN["main · long-lived"]
        MAIN --> APPROVAL["Production environment approval"]
        APPROVAL --> PROD["Deploy prod + version tag"]
    end
    DEVELOP2 --> PR
~~~

Developers deploy dev manually. The QA and production workflows are implemented
locally; they require GitHub and Databricks setup before they can run.

1. Create `develop` from the agreed `main` commit and protect both branches.
   Feature branches merge into `develop` through reviewed pull requests with
   required CI checks. Developers deploy dev manually when needed.
2. A `develop` → `main` pull request runs CI, deploys the proposed release to
   QA, and runs the QA data and training jobs. Train and register a candidate
   model in QA, evaluate it, and publish its version, job links, and metrics to
   the PR. QA runs must not start prod schedules or change the prod alias.
3. Review the QA results and merge the PR. GitHub does not allow authors to
   approve their own PRs.
4. After merge, the production environment waits for your approval. Then deploy
   the verified release to prod, copy the exact
   approved QA model into the prod registry, and assign its `@prod` alias. Create
   a `v<version>` tag from `pyproject.toml` on the released `main` commit. Reject
   an already-used version or tag. Define deployment failure and retry behavior
   before enabling production releases.

QA approval must apply to the exact release tested. Build the wheel once for the
QA candidate, retain it with its commit and checksum, and deploy that same wheel
to prod. Ensure the merged commit has the tested tree and bundle configuration;
if a merge or later change produces different content, rerun QA before release.
Serialize QA deployments or isolate them per release so concurrent PRs cannot
replace each other's jobs or results. Pin data versions and record inputs and job
run IDs so the reviewed evidence is reproducible. Protect release credentials;
do not expose them to untrusted fork pull requests.

Use separate deployment identities and GitHub environments with appropriate
approval rules. Prefer short-lived workload identity federation over stored
long-lived tokens. Check GitHub plan and repository support for required reviews
and protection rules. [GitHub deployment environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)

### Enable the release workflows

The workflows are in `.github/workflows/qa-release.yml` and
`.github/workflows/production-release.yml`. They are not verified end to end.

1. `develop` and `main` now require pull requests and CI; `main` also requires
   the QA check. Protect the release workflows from unreviewed changes.
2. GitHub environments `qa` and `prod` and their workspace variables already
   exist. The user added a required reviewer to QA. The production environment
   requires approval by `pdemeulenaer` and only accepts `main`. Configure
   Databricks workload identity federation for each environment; the policies
   have not been created or tested yet. Configure QA first for the feature PR,
   and prod before the release PR. GitHub obtains short-lived OIDC credentials;
   no service principal OAuth secret is needed in GitHub.
   [Databricks GitHub OIDC setup](https://docs.databricks.com/aws/en/dev-tools/auth/provider-github)
3. The prod principal has read-only access to QA `ml_models` and the existing QA
   experiment. Both were verified using the prod identity.
4. Open a release PR from `develop` to `main`. QA builds one wheel, runs tests,
   deploys it, evaluates a candidate and posts results on the PR. A passing run
   retains the wheel and evidence for 90 days. The production workflow checks
   the matching Git tree, QA run, wheel checksum, model version and
   current Champion before it deploys. A changed Champion requires a new QA run.
5. After merge and production environment approval, the workflow copies and loads
   the exact reviewed candidate before assigning `@prod`; it tags the merged
   commit with `v<version>` from `pyproject.toml`. Existing tags must point to
   that same commit. A retry of an already promoted release is safe.

The QA artifact and experiment permissions must remain available until release.
GitHub reports the repository's OIDC subject prefix as
`repo:pdemeulenaer@31767740/eu-electricity-forecast@1426718305`; append
`:environment:qa` or `:environment:prod` to the corresponding federation policy.
Use the Databricks account ID as the audience. Branch protections and production approval are configured. Before enabling
QA federation on this public repository, ensure untrusted pull requests cannot
use the QA environment and its access to production data.
Model alias updates have no atomic compare-and-set: serialize releases and restrict
other identities from changing `@prod` during promotion. If tagging fails after
promotion, rerun the production release for the same merged PR; inspect any
partially created model version before retrying. Manual QA version 8 lacks the
required release provenance, so a release PR must produce a new candidate.

### CI and QA checks

| Check | Runs | Examples |
| --- | --- | --- |
| Lint | Every PR | Ruff checks selected Python errors |
| Security | Every PR | CodeQL; dependency and secret scanning still need review |
| Unit tests | Every PR | Parsing, revision handling, features, lag cutoffs, splits, metrics, DST |
| Build | Every PR | Build wheel and strict docs build; QA/prod bundle validation runs in release workflows |
| QA integration | Same-repository PR to `develop`; release PR to `main` | Synthetic landing → Bronze → Silver → Gold, revisions, quarantine, replay and QA effective production grants |
| QA deployment and jobs | Release PR | Run bounded pipeline and training tests, verify four zones, logs, output locations, and acceptance metrics |

The integration test creates a uniquely named schema and volume in QA, uploads a
small synthetic fixture and deletes the schema afterward. It checks Bronze replay,
Silver revisions and quarantine, and Gold labels and weekly lags. It inspects
QA effective grants without writing to prod. An interrupted run may require manual
cleanup of a `ci_*` QA schema. The permission check does not establish access from
workspace administrator roles or every possible group membership; review those
separately.

Feature PRs from this repository need approval for the QA environment before the
integration job can run. Both integration checks passed when run manually as the
QA service principal on 16 December 2026; the GitHub Actions path is unverified. Fork PRs skip the credentialed integration job; do not
mark that skipped result as verified. Release PRs run the test in their QA job.
Both require GitHub-to-Databricks federation, which remains to be configured.
Make the `qa-integration` check required for same-repository feature PRs after
federation is working, and choose a separate safe policy for fork contributions.
Run Databricks integration tests in an isolated QA namespace with a service identity, bounded
compute and test data. Make the required checks explicit; where credentials or
compute are unavailable, report the check as blocked rather than passing it.
Set retention and cleanup rules for test data.

## 3. Model registry and promotion

A release PR typically trains a new candidate in QA. Training records an MLflow
experiment and saves the model; registration adds a version to the QA model object.
The rolling job evaluates a retraining policy. A separate QA candidate job is
deployed: it trains and registers one model, then evaluates that saved
version. Production promotion remains planned.

~~~mermaid
flowchart TB
    subgraph QA["QA · release pull request"]
        direction LR
        FIT[Train challenger] --> REG[Register QA version]
        REG --> EVAL[Compare on latest complete week]
        EVAL --> GATE{Acceptance criteria met?}
        GATE -->|No| KEEP[Keep current Champion]
        GATE -->|Yes| REVIEW[Stakeholder reviews PR]
    end
    subgraph PROD["Production · after approval and merge"]
        direction LR
        COPY[Copy approved QA model] --> CHECK[Validate copied model]
        CHECK --> ALIAS[Assign prod alias]
    end
    REVIEW -->|Approved and merged| COPY
~~~

The same trained model is evaluated and promoted. Failed checks or a rejected PR
leave the current Champion in place. This release flow is planned.

Use these Unity Catalog model objects:

| Environment | Registered model |
| --- | --- |
| Dev | `eu_electricity_forecast.ml_models.day_ahead_price_model` |
| QA | `eu_electricity_forecast_qa.ml_models.day_ahead_price_model` |
| Prod | `eu_electricity_forecast_prod.ml_models.day_ahead_price_model` |

For example, QA may register version 7. That version is a candidate; it does
not have the production `@prod` alias. After merge and production environment approval, copy that exact
artifact to the prod model object. The copy receives its own version number,
which may differ from 7. After deployment and checks succeed, assign `@prod`
to the copied version; it is then the Champion used by production inference.
Record both version IDs, source run, PR commit, evaluation, and approval.

Compare the candidate, existing production Champion, and benchmarks on the
same reserved rows, overall and by zone. Give QA only the necessary read access
to the production model; use a separate promotion identity for prod model writes
and alias updates. The minimum coverage is 90% in each zone.
With no Champion, use the benchmarks and an initial acceptance gate. Reload and
validate the artifact before promotion; do not refit it afterward. If the gate,
review, deployment, or copy fails, keep the existing `@prod` alias unchanged.
Keep the previous version for rollback. Repeated release attempts must not
promote an unreviewed model. [Databricks model lifecycle](https://docs.databricks.com/aws/en/machine-learning/manage-model-lifecycle/)

A code deployment alone does not change the production model: the release must
also successfully complete the approved model promotion step.

### Acceptance criteria

Compare mean absolute error (MAE) on the same untouched, held-out rows for the
challenger, the price from 168 hours earlier, and the Champion when one exists.
Report the number of rows and lag coverage overall and by zone. For example,
if a baseline MAE is 50 €/MWh, a 5% margin allows up to 52.5 €/MWh.

The agreed MAE margins are:

- Overall challenger MAE is at most 5% above the weekly baseline and, if a
  Champion exists, at most 5% above its MAE on the same rows.
- At least 3 of the 4 zones meet those same comparisons. In the remaining zone,
  cap the MAE increase at 10% to prevent a large regional regression.
- Require at least 90% comparable quarter-hours in every zone. Inspect missing
  intervals and performance for the week as well.

The QA candidate job and registration have been verified. The automated
promotion workflow is implemented locally but not verified end to end. It returns `pass`, `fail`, or `blocked`.
Coverage below 90% in any zone blocks a decision. All comparisons use the same rows with a label, candidate prediction,
weekly lag and, when applicable, Champion prediction. Report missing rows
separately. Historical lags retain the documented correction assumption.

The QA candidate job reads version-pinned Gold features and labels from prod by
default, saves one model with preprocessing, and registers it in QA. It loads the
production `@prod` Champion when one exists, scores both models on the same
holdout, and logs the report and prediction rows to MLflow. Missing expected
quarter-hours count against coverage. It does not promote the model.

Each run uses the last seven complete UTC days as the validation week. The
challenger trains on all earlier labelled data before the earliest validation
forecast issue time. The Champion must have a `training_cutoff_utc` version
tag no later than that time, or the job stops. The report lists missing
intervals and coverage by zone. The 90% check applies to evaluation, not the
training set.

The job does not establish that the selected week was never inspected or used
for tuning. The historical lag correction assumption still applies. It fails if
the acceptance gate returns `fail` or `blocked`; promotion remains separate.

A manual QA run on 16 December 2026 registered version 8 and passed against the
weekly baseline for 9–15 December, with at least 98% coverage per zone. No prod
Champion existed, so comparing against a Champion remains untested. Version 8
has no release commit or wheel checksum; the release PR must create a new
candidate. Model promotion and GitHub release automation remain to be verified.

### Code version and model lineage

Record the following on **every MLflow training run**, including experiments,
rolling evaluations, and candidate fits. Put the same identifiers on each
registered model version as searchable version tags:

| Identifier | Purpose |
| --- | --- |
| Package version | Value from `pyproject.toml`, for example `0.0.1` |
| Git commit | Exact source revision used to build the wheel |
| Wheel checksum | Identifies the built artifact used by the run |
| Environment and run ID | Where the model was trained and its MLflow run |
| Feature and source Delta versions | Identifies the training features and data |

Read the package version from the installed wheel metadata; CI verifies that it
matches `pyproject.toml` and records the commit and checksum at build time.
Pass build metadata to Databricks jobs with the artifact. A Git tag such as
`v0.0.1` identifies the released `main` commit; it is created later and is not
required for an earlier QA run. Several commits may share a package version, so
use the commit and checksum to distinguish them. For manual dev runs, record the
commit and whether the source had uncommitted changes; mark unavailable details
explicitly. Require complete, clean metadata for QA and production releases.

When copying an approved QA model into production, explicitly set and verify the
lineage tags on the **production model version**, including the QA model name and
version, original run ID, code version, commit, and artifact checksum. Do not
assume tags are automatically copied. Record the production version and approval
as well. This makes both model versions traceable to the same training run and
code even when their registry version numbers differ. The QA job accepts CI build identifiers and logs them on the run and model
version; the GitHub handoff has not yet been verified end to end. Earlier manual
runs do not contain the full set.

## Implementation order

1. Provision the QA and prod catalogs, service identities, storage, and grants.
2. Parameterize and test input/output catalogs and environment-specific paths.
3. Add QA/prod bundle targets, identities, isolation checks, and manual QA runs.
4. Add CI, branch protection, release QA, stakeholder gate, tagging, and prod deployment.
5. Package and register candidates, implement evaluation gates and model promotion.
6. Exercise release failure, repeat deployment, model rejection, and rollback.
