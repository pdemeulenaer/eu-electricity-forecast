# Current handover

Use this page to resume work after the December 2026 release-flow discussion.
The [release plan](../environment-release-plan.md) contains the detailed design.
Check the repository and workspace before assuming a status is still current.

## Where things stand

- Production ingestion is scheduled. The user ran the production backfill and
  ingestion jobs after the November QA coverage failure; their individual run
  results and the effect on the November gaps have not been independently checked.
- On 16 December 2026, manual QA run `1000593765515193` registered candidate
  version 8 and **passed** against the weekly baseline. For 9–15 December UTC,
  overall coverage was 99.0%; every zone exceeded 98%. Overall candidate MAE
  was 95.0 €/MWh versus 137.7 €/MWh for the baseline. No Champion existed.
- Version 8 is a manual candidate with an unknown commit and wheel checksum.
  The release workflow must train a new candidate with complete provenance.
  A prior candidate, version 3, was blocked by insufficient coverage.
- On 16 December, the synthetic Landing-to-Gold and QA effective-permissions
  integration checks passed in Databricks using the QA service principal. The
  71 selected unit tests, documentation build and QA/prod bundle validation
  also passed. The GitHub Actions integration path remains unverified.
- The user added a required reviewer to GitHub's QA environment. Production
  approval and branch protection were previously verified. The QA and prod
  GitHub environment OAuth secrets were added by the user; GitHub Actions
  authentication remains to be tested.
- The local branch is `feature/install-qa-prod-deployment`; the two previously
  outstanding documentation-publishing commits have been pulled. Check
  `git status` before committing or synchronizing.

## Release PR troubleshooting

The first `develop` → `main` QA run passed bundle validation but failed the plan
format check. CI now pins Databricks CLI 1.22.1, which produced a compatible
read-only QA plan locally; rerun QA after the fix reaches `develop`. No model was
trained by the failed run. The schema retention messages are warnings.

GitHub Pages rejected deployment from `develop` because of the `github-pages`
environment's branch rules. In GitHub **Settings → Environments → github-pages**,
allow `develop` and `main` under deployment branches, then rerun the failed Pages
job. Both branches publish the same site; the last successful deployment wins.

## Remaining steps

### First production release

1. **Prepare the feature PR.** Review and commit the current changes on
   `feature/install-qa-prod-deployment`, push the branch and open a PR to
   `develop`. The docs workflow currently publishes from the feature branch,
   `develop` and `main`; the feature branch is temporary.
2. **Test GitHub Actions authentication.** QA and prod use separate service
   principal OAuth secrets in GitHub environment secrets. The workflows use
   OAuth M2M because Free Edition does not expose account-level federation.
   Validate the QA connection in the feature PR; production remains untested.
   See the [release setup](../environment-release-plan.md#enable-the-release-workflows).
3. **Verify and merge into `develop`.** Approve the QA environment and confirm
   the PR's CI and `qa-integration` checks pass on GitHub. After the integration
   check is working, make it required under branch protection. Dev deployment
   remains manual. Fork PRs do not get QA credentials and require a safe policy.
4. **Open the `develop` → `main` release PR.** QA must build the release wheel,
   train and register a new candidate, and report its validation results and
   provenance. Check all four zones, coverage and the 168-hour baseline. If
   there is a Champion by then, compare both models on the same rows.
5. **Approve production after merge.** Review the QA results, merge the PR and
   approve the GitHub production environment. The intended workflow deploys the
   same checked wheel, copies the evaluated QA model into the prod registry,
   validates it, assigns `@prod` and creates the version tag. If there is no
   Champion, a baseline-passing candidate may become the first Champion.
6. **Verify and exercise recovery.** Check the prod model alias, model lineage,
   version tag and job status. Test rejected candidates, deployment failure,
   repeated releases and rollback without replacing an approved Champion.
   Restrict other writers while an alias change is in progress.

### After the first release

7. **Build inference.** Generate next-day features as known at issue time, score
   the Champion for all four zones, and save forecasts with issue time and model
   version. Test repeat runs and daylight-saving days. Check the MLflow warning
   about missing values in integer model inputs using realistic inference data.
8. **Evaluate and monitor.** Join forecasts to later prices; report coverage,
   MAE and RMSE by zone and model against the weekly baseline. Add freshness,
   missing-data and feature-drift checks and alerts.
9. **Automate retraining.** Run candidates on a schedule or monitoring signal,
   with a cooldown and a single active run. Apply the same evaluation and
   approval gates; compare against the existing Champion.
10. **Improve and operate.** Test hyperparameter tuning on earlier rolling
    validation windows; add weather and other features only with trustworthy
    availability times. Add historical correction requerying, replay, runbooks,
    retention and cost controls. Investigate the November gaps separately if
    historical completeness for those dates is needed.

The [implementation plan](../implementation-plan.md) contains completion checks
for each pipeline stage. Current evaluation coverage does not prove that the
November gaps were repaired.

## Release decisions

~~~mermaid
flowchart LR
    A[Feature PR to develop] --> B[Release PR to main]
    B --> C[QA trains and evaluates candidate]
    C -->|Pass and merge| D[Production environment approval]
    D --> E[Copy reviewed model and assign prod alias]
~~~

The candidate is compared with the 168-hour baseline and, if one exists, the
Champion on the same validation rows. Overall MAE may be at most 5% worse than
each comparator; at least three zones must meet that margin, with the remaining
zone no more than 10% worse. Each zone needs at least 90% comparable intervals.
When there is no Champion, a candidate passing the baseline gate can become the
first Champion after approval. The production copy must be the exact evaluated QA
model; its registry version number may differ.

Historical lag features use the latest known historical prices and assume those
values were available at the time. Backfill download timestamps do not reconstruct
past publication times or corrections. A future improvement must requery older
history for corrections; see the [implementation plan](../implementation-plan.md).
