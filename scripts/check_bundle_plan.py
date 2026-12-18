"""Reject bundle plans that delete or recreate resources during CI releases."""

import json
import sys
from pathlib import Path

plan = json.loads(Path(sys.argv[1]).read_text())
if not isinstance(plan, dict) or plan.get("plan_version") != 2 or not isinstance(plan.get("plan"), dict):
    version = plan.get("plan_version") if isinstance(plan, dict) else None
    raise SystemExit(f"Unrecognized bundle plan format (plan_version={version!r}, expected 2)")
unsafe = {name: item.get("action") for name, item in plan["plan"].items()
          if item.get("action") not in {"create", "update", "skip"}}
if unsafe:
    raise SystemExit(f"Release requires manual review of resource actions: {unsafe}")
print("Bundle plan contains no deletions or replacements")
