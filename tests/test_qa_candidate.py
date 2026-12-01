from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from eu_electricity_forecast.qa_candidate import (
    DayAheadModel,
    champion_version,
    holdout_grid,
    latest_validation_week,
    missing_intervals,
    split_candidate_data,
    verify_champion_cutoff,
)


def test_grid_counts_missing_intervals_in_every_zone():
    data = pd.DataFrame({"bidding_zone": ["FR"], "target_interval_start_utc": ["2026-01-01T00:00:00Z"],
                         "label_price_eur_mwh": [10.0]})
    grid = holdout_grid(data, "2026-01-01T00:00:00Z", "2026-01-01T00:30:00Z")
    assert len(grid) == 8
    assert grid.label_price_eur_mwh.notna().sum() == 1


def test_grid_rejects_duplicate_and_non_utc_boundaries():
    data = pd.DataFrame({"bidding_zone": ["FR", "FR"], "target_interval_start_utc": ["2026-01-01T00:00:00Z"] * 2})
    with pytest.raises(ValueError, match="Duplicate"):
        holdout_grid(data, "2026-01-01T00:00:00Z", "2026-01-01T00:30:00Z")
    with pytest.raises(ValueError, match="UTC offsets"):
        holdout_grid(data.iloc[:0], "2026-01-01", "2026-01-02")


def test_training_ends_before_earliest_holdout_issue():
    zones = ["DE_LU", "FR", "NL", "LT"]
    times = pd.date_range("2025-12-01", periods=40, freq="h", tz="UTC")
    rows = [{"bidding_zone": zone, "target_interval_start_utc": stamp,
             "forecast_issue_time_utc": stamp - pd.Timedelta(days=1), "label_price_eur_mwh": 50.0}
            for stamp in times for zone in zones]
    rows += [{"bidding_zone": zone, "target_interval_start_utc": pd.Timestamp("2025-12-05", tz="UTC"),
              "forecast_issue_time_utc": pd.Timestamp("2025-12-03", tz="UTC"), "label_price_eur_mwh": 10.0}
             for zone in zones]
    train, held, cutoff = split_candidate_data(pd.DataFrame(rows), pd.Timestamp("2025-12-05", tz="UTC"),
                                                pd.Timestamp("2025-12-06", tz="UTC"))
    assert cutoff == pd.Timestamp("2025-12-03", tz="UTC")
    assert train.target_interval_start_utc.max() < cutoff
    assert len(held) == 4


def test_champion_lookup_uses_alias_and_does_not_swallow_access_errors():
    client = Mock()
    client.get_registered_model.return_value = SimpleNamespace(aliases={"prod": "7"})
    assert champion_version(client, "prod.ml_models.model") == "7"
    client.get_registered_model.return_value = SimpleNamespace(aliases={})
    assert champion_version(client, "prod.ml_models.model") is None
    client.get_registered_model.side_effect = RuntimeError("access denied")
    with pytest.raises(RuntimeError, match="access denied"):
        champion_version(client, "prod.ml_models.model")


class _Estimator:
    def predict(self, frame):
        return frame["calendar_hour_local"].to_numpy(dtype=float)


def test_packaged_model_reloads_and_keeps_preprocessing(tmp_path):
    import mlflow.pyfunc
    from mlflow.models import infer_signature

    data = pd.DataFrame({"bidding_zone": ["FR", "NL"], "calendar_hour_local": [10.0, 12.0]})
    model = DayAheadModel(_Estimator(), list(data.columns), ["FR", "NL"])
    path = str(tmp_path / "model")
    mlflow.pyfunc.save_model(path=path, python_model=model, signature=infer_signature(data, [10.0, 12.0]),
                             pip_requirements=[])
    loaded = mlflow.pyfunc.load_model(path)
    assert list(loaded.predict(data)) == [10.0, 12.0]


def test_packaged_model_rejects_unknown_zone():
    model = DayAheadModel(_Estimator(), ["bidding_zone", "calendar_hour_local"], ["FR"])
    with pytest.raises(ValueError, match="Unknown bidding zone"):
        model.predict(None, pd.DataFrame({"bidding_zone": ["NL"], "calendar_hour_local": [10.0]}))


def test_week_ends_at_today_utc_midnight():
    start, end = latest_validation_week(pd.Timestamp("2026-11-20T13:45:00Z"))
    assert start.isoformat() == "2026-11-13T00:00:00+00:00"
    assert end.isoformat() == "2026-11-20T00:00:00+00:00"


def test_champion_training_cutoff_must_be_known_and_before_issue():
    client = Mock()
    cutoff = pd.Timestamp("2026-11-12T09:00:00Z")
    client.get_model_version.return_value = SimpleNamespace(tags={})
    with pytest.raises(ValueError, match="no training_cutoff"):
        verify_champion_cutoff(client, "model", "1", cutoff)
    client.get_model_version.return_value.tags = {"training_cutoff_utc": "2026-11-13T00:00:00Z"}
    with pytest.raises(ValueError, match="overlaps"):
        verify_champion_cutoff(client, "model", "1", cutoff)
    client.get_model_version.return_value.tags = {"training_cutoff_utc": "2026-11-12T09:00:00Z"}
    assert verify_champion_cutoff(client, "model", "1", cutoff) == cutoff


def test_missing_intervals_are_grouped():
    frame = pd.DataFrame({"bidding_zone": ["FR"] * 3,
                          "target_interval_start_utc": pd.date_range("2026-11-13", periods=3, freq="15min", tz="UTC"),
                          "label_price_eur_mwh": [None, None, 5.0], "model_prediction": [5.0] * 3,
                          "weekly_lag_baseline_prediction": [5.0] * 3})
    gaps = missing_intervals(frame, False)
    assert len(gaps["FR"]) == 1
    assert gaps["FR"][0]["end_exclusive_utc"] == "2026-11-13T00:30:00+00:00"
