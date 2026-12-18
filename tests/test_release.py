from types import SimpleNamespace

import mlflow.protos.databricks_pb2
import pytest
from mlflow.exceptions import MlflowException

from eu_electricity_forecast.release import promote

COMMIT = "a" * 40
SHA = "b" * 64
QA = "qa.ml_models.model"
PROD = "prod.ml_models.model"


class Registry:
    def __init__(self, champion=None):
        self.champion = champion
        self.qa = SimpleNamespace(run_id="run1", tags={"acceptance_status": "pass", "source_run_id": "run1",
            "release_id": "123", "code_git_commit": COMMIT, "code_wheel_sha256": SHA,
            "evaluated_champion_version": champion or "none", "training_cutoff_utc": "2026-01-01T00:00:00Z"})
        self.versions = {}
        self.alias_updates = 0

    def get_registered_model(self, name):
        if self.champion is None and not self.versions:
            raise MlflowException("missing", error_code=mlflow.protos.databricks_pb2.RESOURCE_DOES_NOT_EXIST)
        return SimpleNamespace(aliases={"prod": self.champion} if self.champion else {})

    def get_model_version(self, name, version):
        return self.qa if name == QA else self.versions[str(version)]

    def get_run(self, run_id):
        return SimpleNamespace(info=SimpleNamespace(status="FINISHED"), data=SimpleNamespace(tags={"acceptance_status": "pass", "release_id": "123", "code.git_commit": COMMIT,
                        "release_wheel_sha256": SHA}, params={"champion_version": self.qa.tags["evaluated_champion_version"]}))

    def search_model_versions(self, query):
        return list(self.versions.values())

    def copy_model_version(self, src_model_uri, dst_name):
        copied = SimpleNamespace(version="4", tags={})
        self.versions["4"] = copied
        return copied

    def set_model_version_tag(self, name, version, key, value):
        self.versions[str(version)].tags[key] = value

    def set_registered_model_alias(self, name, alias, version):
        self.alias_updates += 1
        self.champion = str(version)


def evidence(champion="none"):
    return {"release_id": "123", "qa_version": "2", "run_id": "run1", "evaluated_champion_version": champion,
            "qa_model": QA, "status": "pass", "commit": COMMIT, "wheel_sha256": SHA}


def invoke(client, evidence_value, validate=lambda uri: None):
    return promote(client, evidence_value, qa_model=QA, prod_model=PROD, commit=COMMIT, wheel_sha256=SHA,
                   validate_copy=validate)


def test_first_champion_and_retry_are_idempotent():
    client = Registry()
    assert invoke(client, evidence())["prod_version"] == "4"
    assert client.versions["4"].tags["training_cutoff_utc"] == "2026-01-01T00:00:00Z"
    assert invoke(client, evidence())["already_promoted"] is True
    assert client.alias_updates == 1


def test_failed_copy_validation_never_moves_alias():
    client = Registry("3")
    def reject(uri):
        raise ValueError("bad model")
    with pytest.raises(ValueError, match="bad model"):
        invoke(client, evidence("3"), reject)
    assert client.champion == "3"


def test_changed_champion_or_wrong_artifact_is_rejected():
    client = Registry("3")
    client.champion = "5"
    client.versions["5"] = SimpleNamespace(version="5", tags={})
    with pytest.raises(ValueError, match="Champion changed"):
        invoke(client, evidence("3"))
    client.champion = "3"
    wrong = evidence("3") | {"wheel_sha256": "c" * 64}
    with pytest.raises(ValueError, match="wheel"):
        invoke(client, wrong)


def test_rejected_candidate_never_moves_alias():
    client = Registry()
    client.qa.tags["acceptance_status"] = "fail"
    with pytest.raises(ValueError, match="tags"):
        invoke(client, evidence())
    assert client.champion is None


def test_changed_champion_during_copy_does_not_move_alias():
    client = Registry("3")
    def change_champion(uri):
        client.champion = "5"
    with pytest.raises(ValueError, match="changed during"):
        invoke(client, evidence("3"), change_champion)
    assert client.alias_updates == 0


def test_rollback_restores_previous_version_and_rejects_stale_request():
    from eu_electricity_forecast.rollback import rollback
    client = Registry("3")
    client.versions["2"] = SimpleNamespace(version="2", status="READY", tags={})
    with pytest.raises(ValueError, match="changed since"):
        rollback(client, model_name=PROD, target_version="2", expected_current="4", validate_model=lambda uri: None)
    result = rollback(client, model_name=PROD, target_version="2", expected_current="3", validate_model=lambda uri: None)
    assert result["previous_version"] == "3"
    assert client.champion == "2"


def test_failed_rollback_validation_does_not_move_alias():
    from eu_electricity_forecast.rollback import rollback
    client = Registry("3")
    client.versions["2"] = SimpleNamespace(version="2", status="READY", tags={})
    def reject(uri):
        raise ValueError("bad model")
    with pytest.raises(ValueError, match="bad model"):
        rollback(client, model_name=PROD, target_version="2", expected_current="3", validate_model=reject)
    assert client.champion == "3"
