import pandas as pd
import pytest

from eu_electricity_forecast.acceptance import evaluate_acceptance


def predictions():
    return pd.DataFrame([
        {"bidding_zone": zone, "target_interval_start_utc": f"2026-01-01T{hour:02d}:00:00Z",
         "label_price_eur_mwh": 0, "model_prediction": 10.0,
         "weekly_lag_baseline_prediction": 10, "champion_prediction": 10}
        for zone in ("DE_LU", "FR", "NL", "LT") for hour in range(2)
    ])


def gate(frame, champion=True, coverage=1.0):
    return evaluate_acceptance(frame, minimum_coverage=coverage, champion_exists=champion)


def test_one_zone_may_use_the_larger_margin():
    frame = predictions()
    frame.loc[frame.bidding_zone == "LT", "model_prediction"] = 10.8
    result = gate(frame)
    assert result["status"] == "pass"
    assert result["zones_passing_5_percent"] == 3


def test_two_zones_outside_five_percent_fail():
    frame = predictions()
    frame.loc[frame.bidding_zone.isin(["LT", "FR"]), "model_prediction"] = 10.6
    assert gate(frame)["status"] == "fail"


def test_one_zone_exceeding_ten_percent_fails_even_if_overall_passes():
    frame = predictions()
    frame.loc[frame.bidding_zone == "LT", "model_prediction"] = 11.01
    assert gate(frame)["status"] == "fail"


def test_champion_comparison_is_required_when_present():
    frame = predictions()
    frame["champion_prediction"] = 9
    assert gate(frame)["status"] == "fail"
    assert gate(frame, champion=False)["status"] == "pass"
    with pytest.raises(ValueError, match="champion_prediction"):
        gate(frame.drop(columns="champion_prediction"))


def test_missing_comparator_values_reduce_coverage_on_same_rows():
    frame = predictions()
    frame.loc[0, "weekly_lag_baseline_prediction"] = None
    assert gate(frame)["status"] == "blocked"
    result = gate(frame, coverage=0.5)
    assert result["status"] == "pass"
    assert result["zones"]["DE_LU"]["common_rows"] == 1


def test_missing_zone_and_insufficient_rows_block():
    assert gate(predictions().query("bidding_zone != 'LT'"))["status"] == "blocked"


def test_duplicate_keys_and_bad_coverage_are_rejected():
    frame = predictions()
    with pytest.raises(ValueError, match="Duplicate"):
        gate(pd.concat([frame, frame.iloc[:1]]))
    with pytest.raises(ValueError, match="minimum_coverage"):
        gate(frame, coverage=0)


def test_zero_baseline_does_not_allow_positive_error():
    frame = predictions()
    frame["weekly_lag_baseline_prediction"] = 0
    assert gate(frame, champion=False)["status"] == "fail"
