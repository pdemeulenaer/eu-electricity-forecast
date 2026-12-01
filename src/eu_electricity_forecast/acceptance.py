"""Evaluate a candidate's held-out predictions against promotion criteria."""

from __future__ import annotations

import math

import pandas as pd

ZONES = ("DE_LU", "FR", "NL", "LT")
LABEL = "label_price_eur_mwh"
CANDIDATE = "model_prediction"
BASELINE = "weekly_lag_baseline_prediction"
CHAMPION = "champion_prediction"


def evaluate_acceptance(frame, *, minimum_coverage, champion_exists):
    """Compare forecasts on common rows; return a pass, fail, or blocked report.

    The caller must provide a genuinely held-out, point-in-time-correct set of
    predictions from one candidate and explicitly state if a Champion exists.
    Coverage is the proportion of input rows with all required finite values.
    """
    if not math.isfinite(minimum_coverage) or not 0 < minimum_coverage <= 1:
        raise ValueError("minimum_coverage must be greater than 0 and at most 1")
    if not isinstance(champion_exists, bool):
        raise TypeError("champion_exists must be explicitly True or False")
    required = ["bidding_zone", "target_interval_start_utc", LABEL, CANDIDATE, BASELINE]
    if champion_exists:
        required.append(CHAMPION)
    missing = sorted(set(required) - set(frame.columns))
    if missing:
        raise ValueError(f"Missing required columns: {missing}")
    data = frame[required].copy()
    if data["bidding_zone"].isna().any() or set(data["bidding_zone"]) - set(ZONES):
        raise ValueError("Unknown or missing bidding zone")
    data["target_interval_start_utc"] = pd.to_datetime(data["target_interval_start_utc"], utc=True, errors="coerce")
    if data["target_interval_start_utc"].isna().any():
        raise ValueError("All target timestamps must be valid")
    if data.duplicated(["bidding_zone", "target_interval_start_utc"]).any():
        raise ValueError("Duplicate zone and delivery interval")
    numeric = [LABEL, CANDIDATE, BASELINE] + ([CHAMPION] if champion_exists else [])
    for column in numeric:
        data[column] = pd.to_numeric(data[column], errors="coerce")
    valid = data[numeric].notna().all(axis=1)
    valid &= data[numeric].apply(lambda column: column.map(math.isfinite)).all(axis=1)
    common = data[valid]
    comparators = [BASELINE] + ([CHAMPION] if champion_exists else [])
    reasons = []
    by_zone = {}

    def scores(rows):
        mae = lambda col: float((rows[LABEL] - rows[col]).abs().mean())
        return {"candidate_mae": mae(CANDIDATE), **{f"{col}_mae": mae(col) for col in comparators}}

    def meets(metrics, margin):
        return all(metrics["candidate_mae"] <= metrics[f"{col}_mae"] * (1 + margin) for col in comparators)

    for zone in ZONES:
        all_zone = data[data["bidding_zone"] == zone]
        usable = common[common["bidding_zone"] == zone]
        coverage = len(usable) / len(all_zone) if len(all_zone) else 0.0
        info = {"input_rows": len(all_zone), "common_rows": len(usable), "coverage": coverage}
        if not len(usable) or coverage < minimum_coverage:
            reasons.append(f"{zone}: insufficient common rows or coverage")
        if len(usable):
            metrics = scores(usable)
            info.update(metrics=metrics, passes_5_percent=meets(metrics, 0.05), passes_10_percent=meets(metrics, 0.10))
        by_zone[zone] = info
    report = {"status": "blocked", "champion_exists": champion_exists,
              "minimum_coverage": minimum_coverage, "input_rows": len(data), "common_rows": len(common),
              "coverage": len(common) / len(data) if len(data) else 0.0, "zones": by_zone, "reasons": reasons}
    if reasons:
        return report
    overall = scores(common)
    passes_5 = sum(info["passes_5_percent"] for info in by_zone.values())
    report.update(overall=overall, zones_passing_5_percent=passes_5)
    if not meets(overall, 0.05):
        reasons.append("Overall MAE exceeds the 5% margin")
    if passes_5 < 3:
        reasons.append("Fewer than three zones meet the 5% margin")
    if not all(info["passes_10_percent"] for info in by_zone.values()):
        reasons.append("At least one zone exceeds the 10% margin")
    report["status"] = "fail" if reasons else "pass"
    return report

