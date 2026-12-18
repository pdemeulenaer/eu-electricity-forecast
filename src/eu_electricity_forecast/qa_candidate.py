"""Train and evaluate one QA candidate against the production Champion."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from functools import reduce
from importlib.metadata import version as package_version

import mlflow.pyfunc
import pandas as pd

from eu_electricity_forecast.acceptance import evaluate_acceptance
from eu_electricity_forecast.catalog_policy import validate_source_catalog
from eu_electricity_forecast.training import (
    EXPECTED_ZONES,
    PREDICTORS,
    TARGET,
    _features,
    _log_code_provenance,
    _quote_table,
    _validate_series_selection,
    _weekly_lag_predictions,
    gold_source_versions,
)


class DayAheadModel(mlflow.pyfunc.PythonModel):
    """Keep categorical preprocessing together with the trained estimator."""

    def __init__(self, estimator, columns, categories):
        self.estimator = estimator
        self.columns = columns
        self.categories = categories

    def predict(self, context, model_input, params=None):
        features, columns = _features(model_input, self.categories)
        if columns != self.columns:
            raise ValueError("Input features differ from the saved model")
        if features["bidding_zone"].isna().any():
            raise ValueError("Unknown bidding zone")
        return self.estimator.predict(features)


def holdout_grid(rows, start, end):
    """Include absent quarter-hours so missing data counts against coverage."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("Holdout dates must contain UTC offsets")
    start, end = start.tz_convert("UTC"), end.tz_convert("UTC")
    if start >= end or start != start.floor("15min") or end != end.floor("15min"):
        raise ValueError("Holdout boundaries must be increasing quarter-hour timestamps")
    grid = pd.MultiIndex.from_product(
        [sorted(EXPECTED_ZONES), pd.date_range(start, end, freq="15min", inclusive="left")],
        names=["bidding_zone", "target_interval_start_utc"],
    ).to_frame(index=False)
    result = rows.copy()
    result["target_interval_start_utc"] = pd.to_datetime(result["target_interval_start_utc"], utc=True)
    if result.duplicated(["bidding_zone", "target_interval_start_utc"]).any():
        raise ValueError("Duplicate holdout zone and delivery interval")
    return grid.merge(result, on=["bidding_zone", "target_interval_start_utc"], how="left", validate="one_to_one")


def latest_validation_week(now):
    """Return the last seven complete UTC days, without skipping stale data."""
    now = pd.Timestamp(now)
    if now.tzinfo is None:
        raise ValueError("Current time must contain a timezone")
    end = now.tz_convert("UTC").normalize()
    return end - pd.Timedelta(days=7), end


def verify_champion_cutoff(client, name, version, cutoff):
    """Fail closed when a Champion's training may overlap this evaluation."""
    model = client.get_model_version(name, version)
    value = (model.tags or {}).get("training_cutoff_utc")
    if not value:
        raise ValueError("Champion has no training_cutoff_utc tag; cannot verify evaluation")
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is None:
        raise ValueError("Champion training cutoff must include a timezone")
    if timestamp.tz_convert("UTC") > cutoff:
        raise ValueError("Champion training cutoff overlaps the evaluation issue time")
    return timestamp.tz_convert("UTC")


def missing_intervals(scored, champion_exists):
    """List consecutive gaps by zone for review alongside the coverage metric."""
    required = [TARGET, "model_prediction", "weekly_lag_baseline_prediction"]
    if champion_exists:
        required.append("champion_prediction")
    missing = scored[required].apply(pd.to_numeric, errors="coerce").isna().any(axis=1)
    result = {}
    for zone in sorted(EXPECTED_ZONES):
        times = pd.to_datetime(scored.loc[missing & scored.bidding_zone.eq(zone), "target_interval_start_utc"], utc=True).sort_values()
        ranges = []
        for timestamp in times:
            if ranges and timestamp == ranges[-1][1]:
                ranges[-1][1] = timestamp + pd.Timedelta(minutes=15)
            else:
                ranges.append([timestamp, timestamp + pd.Timedelta(minutes=15)])
        result[zone] = [{"start_utc": a.isoformat(), "end_exclusive_utc": b.isoformat()} for a, b in ranges]
    return result


def split_candidate_data(data, start, end):
    """Keep training labels earlier than every held-out issue time."""
    rows = data.copy()
    rows["target_interval_start_utc"] = pd.to_datetime(rows["target_interval_start_utc"], utc=True)
    rows["forecast_issue_time_utc"] = pd.to_datetime(rows["forecast_issue_time_utc"], utc=True)
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    holdout = rows[(rows.target_interval_start_utc >= start) & (rows.target_interval_start_utc < end)].copy()
    if holdout.empty or holdout.forecast_issue_time_utc.isna().any():
        raise ValueError("Holdout has no rows or missing issue times")
    cutoff = min(start, holdout.forecast_issue_time_utc.min())
    train = rows[(rows.target_interval_start_utc < cutoff) & rows[TARGET].notna()].copy()
    if len(train) < 100 or set(train.bidding_zone) != EXPECTED_ZONES:
        raise ValueError("Need at least 100 earlier labelled training rows across all four zones")
    return train, holdout, cutoff


def read_data(spark, table, series, versions):
    """Read version-pinned production features and labels without dropping missing labels."""
    from pyspark.sql import functions as F

    catalog, schema, _ = table.split(".")
    ft, lt = f"{catalog}.{schema}.day_ahead_features", f"{catalog}.{schema}.day_ahead_price_labels"
    f = spark.sql(f"SELECT * FROM {_quote_table(ft)} VERSION AS OF {versions[ft]}").alias("f")
    l = spark.sql(f"SELECT * FROM {_quote_table(lt)} VERSION AS OF {versions[lt]}").alias("l")
    keys = ("bidding_zone", "target_interval_start_utc", "target_resolution_minutes", "target_auction_series_key")
    condition = reduce(lambda x, y: x & y, (F.col(f"f.{k}") == F.col(f"l.{k}") for k in keys))
    joined = f.join(l, condition, "left").select("f.*", F.col(f"l.{TARGET}").alias(TARGET))
    filters = [(F.col("bidding_zone") == z) & (F.col("target_auction_series_key") == v) for z, v in series.items()]
    joined = joined.where((F.col("target_resolution_minutes") == 15) & reduce(lambda x, y: x | y, filters))
    cols = list(dict.fromkeys(PREDICTORS + list(keys) + ["forecast_issue_time_utc", "feature_set_version", TARGET]))
    return joined.select(*cols).toPandas()


def champion_version(client, name):
    """Return the production alias version; propagate access and service errors."""
    from mlflow.exceptions import MlflowException

    try:
        model = client.get_registered_model(name)
    except MlflowException as exc:
        if exc.error_code == "RESOURCE_DOES_NOT_EXIST":
            return None
        raise
    return (model.aliases or {}).get("prod")


def main():
    import lightgbm as lgb
    import mlflow
    from mlflow.models import infer_signature
    from mlflow.tracking import MlflowClient
    from pyspark.sql import SparkSession

    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("input-catalog", "output-catalog", "production-catalog", "series-by-zone", "experiment-path"):
        parser.add_argument(f"--{arg}", required=True)
    parser.add_argument("--release-id", default="")
    parser.add_argument("--release-commit", default="")
    parser.add_argument("--wheel-sha256", default="")
    args = parser.parse_args()
    if any((args.release_id, args.release_commit, args.wheel_sha256)):
        import re
        if (not args.release_id.isdigit() or not re.fullmatch(r"[0-9a-f]{40}", args.release_commit)
                or not re.fullmatch(r"[0-9a-f]{64}", args.wheel_sha256)):
            raise ValueError("Release requires a run ID, full commit and wheel SHA-256")
    validate_source_catalog(environment="qa", output_catalog=args.output_catalog, input_catalog=args.input_catalog,
                            production_catalog=args.production_catalog)
    if args.output_catalog == args.input_catalog == args.production_catalog:
        raise ValueError("QA must not write to production")
    series = json.loads(args.series_by_zone)
    _validate_series_selection(series)
    start, end = latest_validation_week(pd.Timestamp.now(tz="UTC"))
    holdout_grid(pd.DataFrame(columns=["bidding_zone", "target_interval_start_utc"]), start, end)
    coverage_min = 0.90
    table = f"{args.input_catalog}.gold.day_ahead_training_data"
    spark = SparkSession.builder.getOrCreate()
    versions = gold_source_versions(spark, table)
    data = read_data(spark, table, series, versions)
    train, holdout, cutoff = split_candidate_data(data, start, end)
    holdout_grid(holdout, start, end)
    feature_versions = sorted(data["feature_set_version"].dropna().unique().tolist())
    if len(feature_versions) != 1:
        raise ValueError("Expected exactly one feature set version")
    cats = sorted(EXPECTED_ZONES)
    train_x, features = _features(train, cats)
    holdout_x, _ = _features(holdout, cats)
    candidate = lgb.LGBMRegressor(n_estimators=400, learning_rate=0.04, num_leaves=31, random_state=42, verbosity=-1)
    candidate.fit(train_x, train[TARGET], categorical_feature=["bidding_zone"])
    mlflow.set_registry_uri("databricks-uc")
    mlflow.set_experiment(args.experiment_path)
    client = MlflowClient(registry_uri="databricks-uc")
    qa_model = f"{args.output_catalog}.ml_models.day_ahead_price_model"
    prod_model = f"{args.production_catalog}.ml_models.day_ahead_price_model"
    version = champion_version(client, prod_model)
    if version is not None:
        verify_champion_cutoff(client, prod_model, version, cutoff)
    with mlflow.start_run(run_name="qa-day-ahead-candidate") as run:
        _log_code_provenance(mlflow, args.release_commit or os.environ.get("GIT_COMMIT"))
        mlflow.set_tags({"release_id": args.release_id or "manual", "release_wheel_sha256": args.wheel_sha256 or "unknown"})
        mlflow.log_params({"source_table": table, "holdout_start": start.isoformat(), "holdout_end": end.isoformat(),
                           "training_cutoff": cutoff.isoformat(), "train_rows": len(train),
                           "minimum_coverage": coverage_min,
                           "champion_version": version or "none", "features": json.dumps(features)})
        mlflow.log_dict({"delta_versions": versions, "series_by_zone": series}, "source_lineage.json")
        sample = train_x.iloc[:5].copy()
        sample["bidding_zone"] = sample["bidding_zone"].astype(str)
        packaged = DayAheadModel(candidate, features, cats)
        signature = infer_signature(sample, packaged.predict(None, sample))
        model_info = mlflow.pyfunc.log_model(name="candidate", python_model=packaged, signature=signature,
                                            input_example=sample, code_paths=[os.path.dirname(__file__)])
        registered = mlflow.register_model(model_info.model_uri, qa_model)
        loaded = mlflow.pyfunc.load_model(f"models:/{qa_model}/{registered.version}")
        holdout_x["bidding_zone"] = holdout_x["bidding_zone"].astype(str)
        scored = holdout[["bidding_zone", "target_interval_start_utc", TARGET]].copy()
        scored["model_prediction"] = loaded.predict(holdout_x)
        scored["weekly_lag_baseline_prediction"] = _weekly_lag_predictions(holdout).to_numpy()
        if version is not None:
            champion = mlflow.pyfunc.load_model(f"models:/{prod_model}/{version}")
            scored["champion_prediction"] = champion.predict(holdout_x)
        scored = holdout_grid(scored, start, end)
        result = evaluate_acceptance(scored, minimum_coverage=coverage_min,
                                     champion_exists=version is not None)
        result.update(run_id=run.info.run_id, qa_model=qa_model, qa_version=registered.version,
                      champion_model=prod_model, champion_version=version, holdout_start=start.isoformat(),
                      holdout_end=end.isoformat(), release_id=args.release_id or "manual",
                      commit=args.release_commit or "unknown", wheel_sha256=args.wheel_sha256 or "unknown",
                      missing_intervals_utc=missing_intervals(scored, version is not None))
        mlflow.log_dict(result, "acceptance_report.json")
        mlflow.log_metrics({"acceptance_common_rows": result["common_rows"],
                            "acceptance_coverage": result["coverage"]})
        for key, value in result.get("overall", {}).items():
            mlflow.log_metric(f"acceptance_overall_{key}", value)
        for zone, metrics in result["zones"].items():
            mlflow.log_metric(f"acceptance_{zone}_coverage", metrics["coverage"])
            mlflow.log_metric(f"acceptance_{zone}_common_rows", metrics["common_rows"])
            for key, value in metrics.get("metrics", {}).items():
                mlflow.log_metric(f"acceptance_{zone}_{key}", value)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "holdout_predictions.csv")
            scored.to_csv(path, index=False)
            mlflow.log_artifact(path)
        mlflow.set_tag("acceptance_status", result["status"])
        for key, value in {"source_run_id": run.info.run_id,
                           "training_cutoff_utc": cutoff.isoformat(), "holdout_start": start.isoformat(), "holdout_end": end.isoformat(),
                           "code_package_version": package_version("eu-electricity-forecast"),
                           "code_git_commit": args.release_commit or os.environ.get("GIT_COMMIT", "unknown"),
                           "code_wheel_sha256": args.wheel_sha256 or os.environ.get("WHEEL_SHA256", "unknown"),
                           "release_id": args.release_id or "manual",
                           "evaluated_champion_version": version or "none",
                           "features_delta_version": versions[f"{args.input_catalog}.gold.day_ahead_features"],
                           "labels_delta_version": versions[f"{args.input_catalog}.gold.day_ahead_price_labels"],
                           "feature_set_version": feature_versions[0]}.items():
            client.set_model_version_tag(qa_model, registered.version, key, str(value))
        client.set_model_version_tag(qa_model, registered.version, "acceptance_status", result["status"])
        print(json.dumps(result, sort_keys=True))
        if result["status"] != "pass":
            raise SystemExit(f"Acceptance {result['status']}: {result['reasons']}")


if __name__ == "__main__":
    main()
