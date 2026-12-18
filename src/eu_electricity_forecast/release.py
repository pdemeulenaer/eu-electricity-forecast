"""Verify a reviewed QA candidate and copy it to the production registry."""

from __future__ import annotations

import json
import re


def get_champion(client, model_name):
    """Return the production alias, or None only when the model does not exist."""
    from mlflow.exceptions import MlflowException

    try:
        model = client.get_registered_model(model_name)
    except MlflowException as exc:
        if exc.error_code == "RESOURCE_DOES_NOT_EXIST":
            return None
        raise
    value = (model.aliases or {}).get("prod")
    return str(value) if value is not None else None


def verify_candidate(client, evidence, *, qa_model, prod_model, commit, wheel_sha256):
    """Fail closed unless the saved candidate matches successful QA evidence."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not re.fullmatch(r"[0-9a-f]{64}", wheel_sha256):
        raise ValueError("A full Git commit and wheel SHA-256 are required")
    for key in ("release_id", "qa_version", "run_id", "evaluated_champion_version"):
        if not isinstance(evidence.get(key), str) or not evidence[key]:
            raise ValueError(f"Missing release evidence: {key}")
    if evidence.get("qa_model") != qa_model or evidence.get("status") != "pass":
        raise ValueError("QA evidence does not identify a passing candidate")
    if evidence.get("commit") != commit or evidence.get("wheel_sha256") != wheel_sha256:
        raise ValueError("QA evidence does not match the reviewed code and wheel")
    model = client.get_model_version(qa_model, evidence["qa_version"])
    tags = model.tags or {}
    expected = {
        "acceptance_status": "pass", "source_run_id": evidence["run_id"],
        "release_id": evidence["release_id"], "code_git_commit": commit,
        "code_wheel_sha256": wheel_sha256,
        "evaluated_champion_version": evidence["evaluated_champion_version"],
    }
    if any(tags.get(k) != v for k, v in expected.items()):
        raise ValueError("Candidate tags do not match passing QA evidence")
    if getattr(model, "status", "READY") != "READY":
        raise ValueError("QA model version is not ready")
    if str(model.run_id) != evidence["run_id"]:
        raise ValueError("Candidate points to a different MLflow run")
    run = client.get_run(evidence["run_id"])
    if run.info.status != "FINISHED" or run.data.tags.get("acceptance_status") != "pass":
        raise ValueError("QA MLflow run did not finish and pass")
    if (run.data.tags.get("release_id") != evidence["release_id"]
            or run.data.tags.get("code.git_commit") != commit
            or run.data.tags.get("release_wheel_sha256") != wheel_sha256
            or run.data.params.get("champion_version") != evidence["evaluated_champion_version"]):
        raise ValueError("QA MLflow run lineage does not match the reviewed release")
    current = get_champion(client, prod_model)
    compared = evidence["evaluated_champion_version"]
    if (current or "none") != compared:
        promoted = client.get_model_version(prod_model, current) if current is not None else None
        tags = (promoted.tags or {}) if promoted else {}
        if (tags.get("release_id") == evidence["release_id"]
                and tags.get("source_qa_model") == qa_model
                and tags.get("source_qa_version") == evidence["qa_version"]
                and tags.get("source_run_id") == evidence["run_id"]):
            return model, current, True
        raise ValueError("Production Champion changed since QA evaluation")
    return model, current, False


def promote(client, evidence, *, qa_model, prod_model, commit, wheel_sha256, validate_copy):
    """Copy the evaluated candidate, verify it, then update the prod alias."""
    model, previous, already_promoted = verify_candidate(client, evidence, qa_model=qa_model, prod_model=prod_model,
                                                         commit=commit, wheel_sha256=wheel_sha256)
    if already_promoted:
        validate_copy(f"models:/{prod_model}/{previous}")
        return {"prod_model": prod_model, "prod_version": previous, "already_promoted": True,
                "qa_model": qa_model, "qa_version": evidence["qa_version"], "run_id": evidence["run_id"]}
    release_id = evidence["release_id"]
    versions = list(client.search_model_versions(f"name = '{prod_model}'"))
    matching = [v for v in versions if (v.tags or {}).get("release_id") == release_id
                and (v.tags or {}).get("source_qa_version") == evidence["qa_version"]]
    if len(matching) > 1:
        raise ValueError("Multiple production copies exist for this release")
    copied = matching[0] if matching else client.copy_model_version(
        src_model_uri=f"models:/{qa_model}/{evidence['qa_version']}", dst_name=prod_model)
    for key, value in (model.tags or {}).items():
        client.set_model_version_tag(prod_model, copied.version, key, str(value))
    for key, value in {"source_qa_model": qa_model, "source_qa_version": evidence["qa_version"],
                       "release_id": release_id, "previous_champion_version": previous or "none"}.items():
        client.set_model_version_tag(prod_model, copied.version, key, str(value))
    validate_copy(f"models:/{prod_model}/{copied.version}")
    if get_champion(client, prod_model) != previous:
        raise ValueError("Production Champion changed during promotion")
    client.set_registered_model_alias(prod_model, "prod", copied.version)
    if get_champion(client, prod_model) != str(copied.version):
        raise ValueError("Production alias verification failed")
    return {"prod_model": prod_model, "prod_version": str(copied.version), "previous_version": previous,
            "qa_model": qa_model, "qa_version": evidence["qa_version"], "run_id": evidence["run_id"]}


def main():
    import argparse

    import mlflow
    from mlflow.tracking import MlflowClient

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--qa-model", required=True)
    parser.add_argument("--prod-model", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--wheel-sha256", required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    with open(args.evidence, encoding="utf-8") as file:
        evidence = json.load(file)
    mlflow.set_tracking_uri("databricks")
    mlflow.set_registry_uri("databricks-uc")
    client = MlflowClient(registry_uri="databricks-uc")
    if args.verify_only:
        verify_candidate(client, evidence, qa_model=args.qa_model, prod_model=args.prod_model,
                         commit=args.commit, wheel_sha256=args.wheel_sha256)
        print("QA candidate and production Champion verified")
        return
    result = promote(client, evidence, qa_model=args.qa_model,
                     prod_model=args.prod_model, commit=args.commit, wheel_sha256=args.wheel_sha256,
                     validate_copy=mlflow.pyfunc.load_model)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
