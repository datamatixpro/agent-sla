"""Comprehensive test suite for agent-sla."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from agent_sla import (
    AgentResponse,
    EvalCase,
    EvalSuite,
    SLARunner,
    compare_baseline,
    create_demo_support_agent,
    evaluate_assertions,
)

EXAMPLES_DIR = Path(__file__).resolve().parents[1] / "examples"
SUITE_PATH = EXAMPLES_DIR / "support_agent_suite.json"


def test_all_eight_deterministic_assertions_pass_and_fail() -> None:
    passing = evaluate_assertions(
        {
            "exact_match": '{"status": "ok", "invoice": {"total": 42}}',
            "contains_all": ["status", "invoice"],
            "regex_match": r'"total":\s*42',
            "json_schema_keys": ["status", "invoice.total"],
            "tool_sequence_match": ["fetch_invoice", "verify_total"],
            "max_latency_ms": 500,
            "max_cost_usd": 0.01,
            "no_forbidden_terms": ["sk-live-", "password"],
        },
        output='{"status": "ok", "invoice": {"total": 42}}',
        tool_calls=["fetch_invoice", "verify_total"],
        latency_ms=250.0,
        cost_usd=0.004,
    )
    assert len(passing) == 8
    assert all(r.passed for r in passing)

    failing = evaluate_assertions(
        {
            "exact_match": "EXPECTED",
            "contains_all": ["missing-token"],
            "regex_match": r"^MATCH_ONLY$",
            "json_schema_keys": ["required_key"],
            "tool_sequence_match": ["expected_tool"],
            "max_latency_ms": 100,
            "max_cost_usd": 0.001,
            "no_forbidden_terms": ["secret-leak"],
        },
        output="contains secret-leak and not json",
        tool_calls=["wrong_tool"],
        latency_ms=350.0,
        cost_usd=0.05,
    )
    assert len(failing) == 8
    assert all(not r.passed for r in failing)


def test_tool_sequence_modes() -> None:
    in_order = evaluate_assertions(
        {"tool_sequence_match": {"expected": ["a", "c"], "mode": "in_order"}},
        output="ok",
        tool_calls=["a", "b", "c"],
        latency_ms=10.0,
        cost_usd=0.0,
    )
    assert in_order[0].passed

    subset = evaluate_assertions(
        {"tool_sequence_match": {"expected": ["c", "a"], "mode": "subset"}},
        output="ok",
        tool_calls=["a", "b", "c"],
        latency_ms=10.0,
        cost_usd=0.0,
    )
    assert subset[0].passed


def test_healthy_support_suite_passes_all_sla_thresholds() -> None:
    suite = EvalSuite.from_file(SUITE_PATH)
    report = SLARunner(suite).run(create_demo_support_agent("healthy"))

    assert report.verdict == "PASS"
    assert report.violations == []
    assert report.metrics.total_cases == 8
    assert report.metrics.passed_cases == 8
    assert report.metrics.pass_rate_pct == 100.0
    assert report.metrics.tool_accuracy_pct == 100.0
    assert report.metrics.p95_latency_ms <= suite.thresholds.max_p95_latency_ms
    assert report.metrics.avg_cost_usd <= suite.thresholds.max_avg_cost_usd


def test_degraded_agent_fails_sla_and_triggers_regression_gate() -> None:
    suite = EvalSuite.from_file(SUITE_PATH)
    baseline = SLARunner(suite).run(create_demo_support_agent("healthy"))
    degraded = SLARunner(suite).run(create_demo_support_agent("degraded"))

    assert degraded.verdict == "FAIL"
    assert len(degraded.violations) >= 3

    diff = compare_baseline(baseline, degraded)
    assert diff.status == "REGRESSION"
    assert diff.pass_rate_delta_pct < 0
    assert diff.tool_accuracy_delta_pct < 0
    assert diff.p95_latency_change_pct > 20.0
    assert "SUP-01" in diff.newly_failing_cases
    assert "SUP-04" in diff.newly_failing_cases


def test_runner_handles_agent_exceptions_gracefully() -> None:
    suite = EvalSuite.from_dict(
        {
            "name": "crash-test",
            "cases": [
                {
                    "id": "CRASH-1",
                    "prompt": "trigger exception",
                    "assertions": {"exact_match": "ok", "tool_sequence_match": ["t1"]},
                }
            ],
        }
    )

    def crashing_agent(_case: EvalCase) -> AgentResponse:
        raise RuntimeError("upstream timeout")

    report = SLARunner(suite).run(crashing_agent)
    assert report.verdict == "FAIL"
    assert report.cases[0].error == "RuntimeError: upstream timeout"
    assert report.metrics.tool_accuracy_pct == 0.0


def test_cli_run_gate_and_demo_commands(tmp_path: Path) -> None:
    base_json = tmp_path / "baseline.json"
    curr_json = tmp_path / "degraded.json"

    r_ok = subprocess.run(
        [sys.executable, "-m", "agent_sla.cli", "run", "--suite", str(SUITE_PATH), "--mode", "healthy", "--out", str(base_json)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ok.returncode == 0
    assert "Verdict    : PASS" in r_ok.stdout
    assert base_json.exists()

    r_bad = subprocess.run(
        [sys.executable, "-m", "agent_sla.cli", "run", "--suite", str(SUITE_PATH), "--mode", "degraded", "--out", str(curr_json)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_bad.returncode == 1
    assert "Verdict    : FAIL" in r_bad.stdout

    r_gate_fail = subprocess.run(
        [sys.executable, "-m", "agent_sla.cli", "gate", "--baseline", str(base_json), "--current", str(curr_json), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_gate_fail.returncode == 1
    payload = json.loads(r_gate_fail.stdout)
    assert payload["status"] == "REGRESSION"

    r_gate_pass = subprocess.run(
        [sys.executable, "-m", "agent_sla.cli", "gate", "--baseline", str(base_json), "--current", str(base_json)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_gate_pass.returncode == 0
    assert "CI/CD Regression Gate: PASS" in r_gate_pass.stdout

    r_demo = subprocess.run(
        [sys.executable, "-m", "agent_sla.cli", "demo"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_demo.returncode == 0
    assert "Continuous CI/CD SLA Regression Gate" in r_demo.stdout
