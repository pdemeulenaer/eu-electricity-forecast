# Current handover

Use this page to resume work after the December 2026 release-flow discussion.
The [release plan](../environment-release-plan.md) contains the detailed design.
Check the repository and workspace before assuming a status is still current.

## Where things stand

- Production ingestion is scheduled. The user ran the production historical
  backfill and ingestion jobs after the QA coverage failure described below;
  their completion and effect on coverage have not yet been verified.
- QA reads production Gold data and writes its candidate to the QA catalog.
  The QA job successfully registered model version 2 and passed the baseline
  gate on 20 November. There was no production Champion at that time.
- A later QA run registered version 3 but was **blocked**, not accepted: weekly
  lag coverage was below 90% in every zone. Its validation week was
  24 November–1 December 2026 UTC. On 27–28 November, many 168-hour lags
  were missing. The run was cancelled after the first blocked attempt to stop
  a retry. Version 3 must not be promoted.
- The user ran backfill and ingestion in dev and then in prod. Backfill skips
  completed request windows, so those runs do not by themselves prove the
  missing data was recovered.

## Next steps

1. Check that the production backfill and ingestion runs succeeded. Check the
   weekly-lag coverage in production Gold for the affected dates.
2. Run the QA candidate job once, then inspect its latest validation-week
   coverage and acceptance report:

   ```bash
   databricks bundle run qa_candidate -t qa --profile qa
   ```

   This trains and registers a new QA candidate. It does not promote a model.
   If coverage remains below 90% in any zone, investigate missing source prices
   and completed backfill windows before retrying. The validation week moves
   with the run date, so it may differ from the earlier blocked week.
3. Finish the GitHub Actions release setup and test a release end to end. The
   workflows and promotion/rollback code are implemented **locally**, but have
   not been tested end to end. Databricks workload identity federation policies
   for GitHub's QA and prod environments are still needed. Secure QA access
   against untrusted pull requests before enabling it. Follow the setup in the
   [release plan](../environment-release-plan.md#enable-the-release-workflows).
4. Review the uncommitted changes and use a feature branch for the PR to
   `develop`. Both `develop` and `main` exist and are protected. The production
   GitHub environment requires approval after merge; the PR author can provide
   that environment approval. No production model has been promoted by this flow.

The repository had uncommitted release-flow changes on `main` at handover. Do not
assume that code is deployed or discard those changes. Recheck `git status`.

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
