import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_prebuilt_wheel_is_verified_without_rebuilding(tmp_path):
    (tmp_path / "dist").mkdir()
    wheel = tmp_path / "dist" / "model.whl"
    wheel.write_bytes(b"reviewed wheel")
    env = os.environ | {"BUNDLE_PREBUILT_SHA256": hashlib.sha256(wheel.read_bytes()).hexdigest()}
    script = ROOT / "scripts" / "build_artifact.py"
    assert subprocess.run([sys.executable, str(script)], cwd=tmp_path, env=env, check=False).returncode == 0
    wheel.write_bytes(b"different wheel")
    assert subprocess.run([sys.executable, str(script)], cwd=tmp_path, env=env, check=False).returncode != 0


def test_release_plan_rejects_resource_deletions(tmp_path):
    path = tmp_path / "plan.json"
    script = ROOT / "scripts" / "check_bundle_plan.py"
    path.write_text(json.dumps({"plan_version": 2, "plan": {"jobs.test": {"action": "update"}}}))
    assert subprocess.run([sys.executable, str(script), str(path)], check=False).returncode == 0
    path.write_text(json.dumps({"plan_version": 2, "plan": {"volumes.landing": {"action": "delete"}}}))
    assert subprocess.run([sys.executable, str(script), str(path)], check=False).returncode != 0
