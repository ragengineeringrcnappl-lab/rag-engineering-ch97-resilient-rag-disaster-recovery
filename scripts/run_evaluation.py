"""Measures the running stack and writes docs/evaluation/evaluation-report.json.

Phases (each one is recorded with its own numbers):
  A normal operation: every evaluation query, 20 passes, latency percentiles, grounded-answer success
  B model outage: generation fails; modes, latency, breaker state, retry amplification
  C vector store outage: warm cache, then retrieval fails; modes, unauthorised citations
  D disaster recovery: backup, measured RPO at failure time, verified restore, measured RTO

Phases B and C need the data service started with FAULT_INJECTION_ENABLED=true; they are skipped otherwise.
Usage (stack running):  python scripts/run_evaluation.py
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _client import DATA, call, login  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "evaluation" / "evaluation-report.json"
QUERIES = json.loads((ROOT / "backend" / "data" / "fixtures" / "eval_queries.json").read_text())["queries"]
CORPUS = {d["doc_id"]: set(d["acl"]) for d in json.loads((ROOT / "backend" / "data" / "fixtures" / "airline_ops_corpus.json").read_text())["documents"]}
USER_FOR_ROLE = {"maintenance_engineer": "mx-tomas", "controller": "ops-mira", "duty_manager": "duty-helen", "sre": "sre-kofi"}


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, int(round(p / 100 * len(ordered) + 0.5)) - 1))
    return round(ordered[k], 1)


def ask(token: str, question: str) -> tuple[int, dict, float]:
    started = time.monotonic()
    status, body = call(DATA, "/v1/query", method="POST", token=token, body={"question": question})
    return status, body, round((time.monotonic() - started) * 1000, 1)


def roles_user(query: dict) -> str:
    return USER_FOR_ROLE[query["roles"][0]]


def faults_enabled(token: str) -> bool:
    _, status = call(DATA, "/v1/status", token=token)
    return bool(status["fault_injection_enabled"])


def unauthorised(body: dict, roles: list[str]) -> int:
    return sum(1 for c in body.get("citations", []) if not (set(roles) & CORPUS.get(c["doc_id"], set())) and c["source_system"] != "approved-cache")


def phase_normal(passes: int = 20) -> dict:
    tokens = {u: login(u) for u in USER_FOR_ROLE.values()}
    latencies, grounded, answered, modes = [], 0, 0, {}
    total = 0
    for _ in range(passes):
        for q in QUERIES:
            total += 1
            status, body, ms = ask(tokens[roles_user(q)], q["question"])
            latencies.append(ms)
            if status != 200:
                continue
            answered += 1
            modes[body["mode"]] = modes.get(body["mode"], 0) + 1
            if body["mode"] == "generated" and any(c["doc_id"] == q["expected_doc_id"] for c in body.get("citations", [])):
                grounded += 1
    return {
        "requests": total,
        "availability_any_mode": round(answered / total, 4),
        "grounded_answer_success": round(grounded / total, 4),
        "modes": modes,
        "latency_ms": {"p50": pct(latencies, 50), "p95": pct(latencies, 95), "p99": pct(latencies, 99), "mean": round(statistics.mean(latencies), 1)},
    }


def phase_model_outage(sre: str, passes: int = 5) -> dict:
    tokens = {u: login(u) for u in USER_FOR_ROLE.values()}
    call(DATA, "/v1/chaos/faults", method="POST", token=sre, body={"dependency": "model", "mode": "fail"})
    try:
        before = next(d for d in call(DATA, "/v1/status", token=sre)[1]["dependencies"] if d["dependency"] == "model")
        modes, latencies, answered = {}, [], 0
        for _ in range(passes):
            for q in QUERIES:
                status, body, ms = ask(tokens[roles_user(q)], q["question"])
                latencies.append(ms)
                if status == 200:
                    answered += 1
                    modes[body["mode"]] = modes.get(body["mode"], 0) + 1
        after = next(d for d in call(DATA, "/v1/status", token=sre)[1]["dependencies"] if d["dependency"] == "model")
        calls = after["requests"] - before["requests"]
        attempts = after["attempts"] - before["attempts"]
        return {
            "requests": passes * len(QUERIES),
            "answered_any_mode": answered,
            "modes": modes,
            "latency_ms": {"p50": pct(latencies, 50), "p95": pct(latencies, 95), "p99": pct(latencies, 99)},
            "model_breaker_state": after["breaker_state"],
            "model_logical_calls": calls,
            "model_attempts": attempts,
            "retry_amplification": round(attempts / calls, 2) if calls else None,
            "retry_bound": 1 + before["retry_limit"],
        }
    finally:
        call(DATA, "/v1/chaos/faults", method="DELETE", token=sre)
        time.sleep(2.5)  # wait for the half-open probe window before the next phase


def phase_vector_outage(sre: str) -> dict:
    tokens = {u: login(u) for u in USER_FOR_ROLE.values()}
    mx_queries = [q for q in QUERIES if q["roles"] == ["maintenance_engineer"]]
    for q in mx_queries:  # warm the approved-answer cache while healthy
        ask(tokens["mx-tomas"], q["question"])
    call(DATA, "/v1/chaos/faults", method="POST", token=sre, body={"dependency": "vector_store", "mode": "fail"})
    try:
        modes, unauthorised_total, latencies = {}, 0, []
        for q in mx_queries:
            status, body, ms = ask(tokens["mx-tomas"], q["question"])
            latencies.append(ms)
            modes[body["mode"]] = modes.get(body["mode"], 0) + 1
            unauthorised_total += unauthorised(body, ["maintenance_engineer"])
        _, probe, _ = ask(login("partner-guest"), mx_queries[0]["question"])
        return {
            "requests": len(mx_queries),
            "modes": modes,
            "generated_during_outage": modes.get("generated", 0),
            "unauthorised_citations": unauthorised_total,
            "partner_probe_mode": probe["mode"],
            "latency_ms": {"p50": pct(latencies, 50), "p95": pct(latencies, 95)},
        }
    finally:
        call(DATA, "/v1/chaos/faults", method="DELETE", token=sre)
        time.sleep(2.5)


def phase_dr(sre: str) -> dict:
    created = datetime.now(timezone.utc)
    status, backup = call(DATA, "/v1/backups", method="POST", token=sre)
    if status != 200:
        return {"error": backup}
    time.sleep(3)  # the failure happens 3 s after the last backup in this measurement
    failure = datetime.now(timezone.utc)
    rpo = round((failure - datetime.fromisoformat(backup["created_at"])).total_seconds(), 1)
    status, restored = call(DATA, f"/v1/backups/{backup['backup_id']}/restore", method="POST", token=sre)
    return {
        "backup_id": backup["backup_id"],
        "backup_sha256": backup["sha256"],
        "backup_chunks": backup["chunk_count"],
        "measured_rpo_seconds": rpo,
        "declared_rpo_seconds": 900,
        "restore_status": status,
        "restore_reconciled": restored.get("reconciled") if isinstance(restored, dict) else None,
        "measured_rto_seconds": restored.get("elapsed_seconds") if isinstance(restored, dict) else None,
        "declared_rto_seconds": 30,
        "requeued_jobs": restored.get("requeued_jobs") if isinstance(restored, dict) else None,
        "created_at": created.isoformat(),
    }


def main() -> None:
    sre_token = login("sre-kofi")
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "fault_injection_enabled": faults_enabled(sre_token)}
    print("A. normal operation ...", flush=True)
    report["A_normal"] = phase_normal()
    if report["fault_injection_enabled"]:
        print("B. model outage ...", flush=True)
        report["B_model_outage"] = phase_model_outage(sre_token)
        print("C. vector store outage ...", flush=True)
        report["C_vector_outage"] = phase_vector_outage(sre_token)
    else:
        report["B_model_outage"] = report["C_vector_outage"] = "skipped: FAULT_INJECTION_ENABLED is off"
    print("D. disaster recovery ...", flush=True)
    report["D_disaster_recovery"] = phase_dr(sre_token)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
