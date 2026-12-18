"""Bounded QA integration checks; never write to the production catalog."""

import io
import json
import os
import uuid

import pytest
from databricks.connect import DatabricksSession
from databricks.sdk import WorkspaceClient
from databricks.sdk.service.catalog import VolumeType

from eu_electricity_forecast.bronze import run_autoloader
from eu_electricity_forecast.entsoe import load_config
from eu_electricity_forecast.gold import (
    build_day_ahead_features,
    build_day_ahead_price_labels,
    build_day_ahead_training_view,
)
from eu_electricity_forecast.silver import run_silver

QA_CATALOG = "eu_electricity_forecast_qa"
PROD_CATALOG = "eu_electricity_forecast_prod"
QA_PRINCIPAL = "e6d071ea-8492-46d9-9fe2-d62acb170e5a"


@pytest.fixture(scope="module")
def qa_workspace():
    if os.environ.get("RUN_QA_INTEGRATION") != "1":
        pytest.skip("Set RUN_QA_INTEGRATION=1 with QA Databricks credentials")
    client = WorkspaceClient()
    identity = client.current_user.me()
    if identity.user_name != QA_PRINCIPAL:
        pytest.fail("Integration tests must run as the QA service principal")
    return client


def test_qa_effective_production_grants_are_read_only(qa_workspace):
    """Check effective grants without attempting a write to production."""
    forbidden = {"ALL_PRIVILEGES", "CREATE_TABLE", "CREATE_SCHEMA", "CREATE_MODEL", "CREATE_VOLUME",
                 "MODIFY", "WRITE_VOLUME", "MANAGE", "OWN"}
    for schema in ("landing", "bronze", "silver", "gold", "ml_models"):
        name = f"{PROD_CATALOG}.{schema}"
        assignments = qa_workspace.grants.get_effective("schema", name, principal=QA_PRINCIPAL)
        privileges = {p.privilege.value for a in assignments.privilege_assignments or []
                      for p in a.privileges or []}
        assert "USE_SCHEMA" in privileges, (name, privileges)
        assert not privileges.intersection(forbidden), (name, privileges)
        if schema in {"bronze", "silver", "gold"}:
            assert "SELECT" in privileges, (name, privileges)
        assert qa_workspace.schemas.get(name).owner != QA_PRINCIPAL
    assert qa_workspace.catalogs.get(PROD_CATALOG).owner != QA_PRINCIPAL


def _record(date, value, key, revision=1):
    return {
        "timestamp_utc": f"{date}T12:00:00Z", "interval_end_utc": f"{date}T12:15:00Z",
        "bidding_zone": "DE_LU", "data_item": "day_ahead_prices", "value": value,
        "unit": "EUR/MWh", "resolution_minutes": 15, "source_revision": revision,
        "source_record_key": key, "source_record_version_key": f"{key}-v{revision}",
        "first_seen_at_utc": "2026-02-01T00:00:00Z", "auction_type": "A01",
        "contract_type": "A01", "classification_sequence": 1,
    }


def test_landing_through_gold_revisions_and_replay(qa_workspace):
    """Ingest a fixture, preserve revisions, build labels/lags, and replay it."""
    spark = DatabricksSession.builder.getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    schema = f"ci_{uuid.uuid4().hex[:16]}"
    assert QA_CATALOG != PROD_CATALOG
    spark.sql(f"CREATE SCHEMA {QA_CATALOG}.{schema}")
    try:
        qa_workspace.volumes.create(QA_CATALOG, schema, "landing", VolumeType.MANAGED)
        root = f"/Volumes/{QA_CATALOG}/{schema}/landing"
        rows = [
            _record("2026-01-01", 40.0, "week"),
            _record("2026-01-07", 60.0, "day"),
            _record("2026-01-08", 80.0, "target"),
            _record("2026-01-08", 90.0, "target", revision=2),
            _record("2026-01-09", None, "invalid"),
        ]
        content = "\n".join(json.dumps(row) for row in rows) + "\n"
        qa_workspace.files.upload(f"{root}/data/fixture.json", io.BytesIO(content.encode()))
        run_autoloader(landing_dir=root, catalog=QA_CATALOG, schema=schema)
        run_silver(catalog=QA_CATALOG, bronze_schema=schema, silver_schema=schema)
        build_day_ahead_features(catalog=QA_CATALOG, silver_schema=schema, gold_schema=schema, config=load_config())
        build_day_ahead_price_labels(catalog=QA_CATALOG, silver_schema=schema, gold_schema=schema)
        build_day_ahead_training_view(catalog=QA_CATALOG, gold_schema=schema)
        prefix = f"{QA_CATALOG}.{schema}"
        assert spark.table(f"{prefix}.bronze_entsoe_observations").count() == 5
        assert spark.table(f"{prefix}.silver_prices").count() == 4
        assert spark.table(f"{prefix}.silver_quarantine").count() == 1
        current = spark.table(f"{prefix}.silver_prices_current").where("source_record_key = 'target'").collect()
        assert len(current) == 1 and current[0].value == 90.0
        target = spark.table(f"{prefix}.day_ahead_training_data").where(
            "target_interval_start_utc = TIMESTAMP '2026-01-08 12:00:00'"
        ).collect()
        assert len(target) == 1
        assert target[0].label_price_eur_mwh == 90.0
        assert target[0].price_lag_168h_eur_mwh == 40.0
        assert "label_price_eur_mwh" not in spark.table(f"{prefix}.day_ahead_features").columns
        run_autoloader(landing_dir=root, catalog=QA_CATALOG, schema=schema)
        run_silver(catalog=QA_CATALOG, bronze_schema=schema, silver_schema=schema)
        assert spark.table(f"{prefix}.bronze_entsoe_observations").count() == 5
        assert spark.table(f"{prefix}.silver_prices").count() == 4
        assert spark.table(f"{prefix}.silver_quarantine").count() == 1
        build_day_ahead_features(catalog=QA_CATALOG, silver_schema=schema, gold_schema=schema, config=load_config())
        build_day_ahead_price_labels(catalog=QA_CATALOG, silver_schema=schema, gold_schema=schema)
        replayed = spark.table(f"{prefix}.day_ahead_training_data").where(
            "target_interval_start_utc = TIMESTAMP '2026-01-08 12:00:00'"
        ).collect()
        assert len(replayed) == 1
        assert replayed[0].label_price_eur_mwh == 90.0
        assert replayed[0].price_lag_168h_eur_mwh == 40.0
    finally:
        spark.sql(f"DROP SCHEMA IF EXISTS {QA_CATALOG}.{schema} CASCADE")
