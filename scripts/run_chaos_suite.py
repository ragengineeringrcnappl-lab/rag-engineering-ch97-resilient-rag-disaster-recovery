"""Runs the five chaos experiments against the data service, checks reproducibility, and writes
docs/evaluation/chaos-report.json. Needs FAULT_INJECTION_ENABLED=true on the data service.

Usage: python scripts/run_chaos_suite.py [--seed 97] [--release release-2026.12]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _client import DATA, call, login  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "evaluation" / "chaos-report.json"
NAMES = ["model_outage", "vector_store_outage", "queue_backlog", "source_connector_failure", "corrupted_candidate_index"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=97)
    parser.add_argument("--release", default="release-2026.12")
    args = parser.parse_args()
    sre = login("sre-kofi")
    status, body = call(DATA, "/v1/status", token=sre)
    if not body.get("fault_injection_enabled"):
        print("Fault injection is off on the data service. Start with FAULT_INJECTION_ENABLED=true.")
        return 2
    reports = []
    for name in NAMES:
        status, report = call(DATA, f"/v1/chaos/experiments/{name}/run?seed={args.seed}&release_id={args.release}", method="POST", token=sre, timeout=300)
        if status != 200:
            print(f"{name}: HTTP {status} {report}")
            return 1
        failed = [c["name"] for c in report["checks"] if not c["passed"]]
        print(f"{name:28s} {'PASS' if report['passed'] else 'FAIL'}  checks={len(report['checks'])}  hash={report['report_hash'][:16]}  {('failed: ' + ', '.join(failed)) if failed else ''}")
        reports.append(report)
    # Reproducibility: the same experiment, seed and release must give the same report hash.
    _, again = call(DATA, f"/v1/chaos/experiments/model_outage/run?seed={args.seed}&release_id={args.release}", method="POST", token=sre, timeout=300)
    first = next(r for r in reports if r["experiment"] == "model_outage")
    reproducible = again["report_hash"] == first["report_hash"]
    print(f"reproducible model_outage hash with seed {args.seed}: {reproducible}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"seed": args.seed, "release_id": args.release, "all_passed": all(r["passed"] for r in reports), "reproducible": reproducible, "experiments": reports}, indent=2), encoding="utf-8")
    return 0 if all(r["passed"] for r in reports) and reproducible else 1


if __name__ == "__main__":
    raise SystemExit(main())
