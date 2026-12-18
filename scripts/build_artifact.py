"""Build normally, or verify and reuse a CI-provided wheel."""

import hashlib
import os
import subprocess
from pathlib import Path

expected = os.environ.get("BUNDLE_PREBUILT_SHA256")
if expected:
    wheels = list(Path("dist").glob("*.whl"))
    if len(wheels) != 1 or hashlib.sha256(wheels[0].read_bytes()).hexdigest() != expected:
        raise SystemExit("The prebuilt release wheel is missing or its SHA-256 does not match")
    print(f"Using verified release wheel: {wheels[0]}")
else:
    subprocess.run(["uv", "build", "--wheel"], check=True)
