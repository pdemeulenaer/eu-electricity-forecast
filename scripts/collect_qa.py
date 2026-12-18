"""Wait for a QA job, then write the candidate evidence and review summary."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def cli(*args):
    result = subprocess.run(["databricks", *args, "-o", "json"], check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


job_run_id = sys.argv[1]
deadline = time.monotonic() + 3600
while time.monotonic() < deadline:
    job = cli("jobs", "get-run", job_run_id)
    state = job["state"]["life_cycle_state"]
    if state in {"TERMINATED", "SKIPPED", "INTERNAL_ERROR"}:
        break
    time.sleep(15)
else:
    raise SystemExit("QA job timed out; inspect its run in Databricks")
tasks = [t for t in job.get("tasks", []) if t.get("task_key") == "train_evaluate"]
if not tasks:
    raise SystemExit("QA candidate task not found")
output = cli("jobs", "get-run-output", str(tasks[-1]["run_id"]))
reports = []
for line in output.get("logs", "").splitlines():
    try:
        value = json.loads(line)
        if isinstance(value, dict) and "qa_version" in value and "zones" in value:
            reports.append(value)
    except json.JSONDecodeError:
        continue
if len(reports) != 1:
    Path("qa-summary.md").write_text(f"## QA model evaluation\n\nQA job did not produce an evaluation report. "
                                       f"[Inspect the run]({job['run_page_url']}).\n")
    raise SystemExit(f"QA job failed or produced no report: {output.get('error', job['state'])}")
report = reports[0]
evidence = {"qa_model": report["qa_model"], "qa_version": str(report["qa_version"]),
            "run_id": report["run_id"], "status": report["status"],
            "pr_number": os.environ["PR_NUMBER"],
            "evaluated_champion_version": str(report.get("champion_version") or "none"),
            "release_id": report["release_id"], "commit": report["commit"], "wheel_sha256": report["wheel_sha256"]}
if (evidence["release_id"] != os.environ["GITHUB_RUN_ID"]
        or evidence["commit"] != os.environ["PR_HEAD_SHA"]
        or evidence["wheel_sha256"] != os.environ["BUNDLE_PREBUILT_SHA256"]):
    raise SystemExit("QA report does not match the release under review")
Path("release-evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
lines = ["## QA model evaluation", "", f"Candidate: `{evidence['qa_model']}` version **{evidence['qa_version']}**",
         f"Validation: `{report['holdout_start']}` to `{report['holdout_end']}` (end exclusive)",
         f"Champion compared: **{evidence['evaluated_champion_version']}**",
         f"Result: **{evidence['status']}**", f"[Databricks run]({job['run_page_url']})", "",
         "| Zone | Coverage | Candidate MAE | 168-hour baseline MAE |", "| --- | ---: | ---: | ---: |"]
def score(metrics, key):
    value = metrics.get(key)
    return f"{value:.1f}" if value is not None else "—"


for zone, data in report["zones"].items():
    metrics = data.get("metrics", {})
    lines.append(f"| {zone} | {data['coverage']:.1%} | {score(metrics, 'candidate_mae')} | "
                 f"{score(metrics, 'weekly_lag_baseline_prediction_mae')} |")
if report.get("champion_version") is not None:
    lines += ["", "| Zone | Champion MAE |", "| --- | ---: |"]
    for zone, data in report["zones"].items():
        lines.append(f"| {zone} | {score(data.get('metrics', {}), 'champion_prediction_mae')} |")
lines += ["", "MAE is in €/MWh; all methods use the same comparable rows."]
if report.get("reasons"):
    lines += ["", "Reasons: " + "; ".join(report["reasons"])]
Path("qa-summary.md").write_text("\n".join(lines) + "\n")
if job["state"].get("result_state") != "SUCCESS" or evidence["status"] != "pass":
    raise SystemExit(f"QA did not pass: {report.get('reasons', [])}")
