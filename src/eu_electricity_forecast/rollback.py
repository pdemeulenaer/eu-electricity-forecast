"""Restore a previous production model version after explicit approval."""

import argparse
import json

from eu_electricity_forecast.release import get_champion


def rollback(client, *, model_name, target_version, expected_current, validate_model):
    """Validate the old model and current alias before restoring the alias."""
    if not target_version.isdigit() or not expected_current.isdigit():
        raise ValueError("Both version numbers must be positive integers")
    if int(target_version) < 1 or int(expected_current) < 1:
        raise ValueError("Both version numbers must be positive integers")
    current = get_champion(client, model_name)
    if current != expected_current:
        raise ValueError("Champion changed since rollback was requested")
    version = client.get_model_version(model_name, target_version)
    if version.status != "READY":
        raise ValueError("Rollback target is not ready")
    validate_model(f"models:/{model_name}/{target_version}")
    if get_champion(client, model_name) != current:
        raise ValueError("Champion changed during rollback validation")
    client.set_registered_model_alias(model_name, "prod", target_version)
    if get_champion(client, model_name) != target_version:
        raise ValueError("Rollback alias verification failed")
    return {"model": model_name, "previous_version": current, "prod_version": target_version}


def main():
    import mlflow
    import mlflow.pyfunc
    from mlflow.tracking import MlflowClient

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--expected-current", required=True)
    args = parser.parse_args()
    mlflow.set_tracking_uri("databricks")
    mlflow.set_registry_uri("databricks-uc")
    result = rollback(MlflowClient(registry_uri="databricks-uc"), model_name=args.model,
                      target_version=args.version, expected_current=args.expected_current,
                      validate_model=mlflow.pyfunc.load_model)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
