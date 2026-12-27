"""SLA eval runner, percentile telemetry, and CI/CD baseline regression comparator."""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .suite import AssertionResult, EvalCase, EvalSuite, SLAThresholds, evaluate_assertions


@dataclass
class AgentResponse:
    """Normalized response returned by any target agent callable."""

    output: str
    tool_calls: list[str] = field(default_factory=list)
    latency_ms: float | None = None
    cost_usd: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def coerce(cls, value: "AgentResponse | dict[str, Any]") -> "AgentResponse":
        if isinstance(value, cls):
            return value
        if isinstance(value, dict):
            return cls(
                output=str(value.get("output", "")),
                tool_calls=[str(t) for t in value.get("tool_calls", [])],
                latency_ms=float(value["latency_ms"]) if value.get("latency_ms") is not None else None,
                cost_usd=float(value.get("cost_usd", 0.0)),
                metadata=dict(value.get("metadata", {})),
            )
        raise TypeError(f"Agent callable must return AgentResponse or dict, got {type(value).__name__}")


@dataclass(frozen=True)
class CaseResult:
    """Evaluation result for a single EvalCase."""

    case_id: str
    category: str
    passed: bool
    latency_ms: float
    cost_usd: float
    tool_calls: list[str]
    tool_check_passed: bool | None
    assertions: list[AssertionResult]
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "category": self.category,
            "passed": self.passed,
            "latency_ms": round(self.latency_ms, 2),
            "cost_usd": round(self.cost_usd, 6),
            "tool_calls": self.tool_calls,
            "tool_check_passed": self.tool_check_passed,
            "assertions": [a.to_dict() for a in self.assertions],
            "error": self.error,
        }


@dataclass(frozen=True)
class SuiteMetrics:
    """Aggregated reliability, latency, tool accuracy, and unit cost metrics."""

    total_cases: int
    passed_cases: int
    failed_cases: int
    pass_rate_pct: float
    tool_cases: int
    tool_accuracy_pct: float
    p50_latency_ms: float
    p95_latency_ms: float
    avg_cost_usd: float
    total_cost_usd: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_cases": self.total_cases,
            "passed_cases": self.passed_cases,
            "failed_cases": self.failed_cases,
            "pass_rate_pct": round(self.pass_rate_pct, 2),
            "tool_cases": self.tool_cases,
            "tool_accuracy_pct": round(self.tool_accuracy_pct, 2),
            "p50_latency_ms": round(self.p50_latency_ms, 2),
            "p95_latency_ms": round(self.p95_latency_ms, 2),
            "avg_cost_usd": round(self.avg_cost_usd, 6),
            "total_cost_usd": round(self.total_cost_usd, 6),
        }


@dataclass(frozen=True)
class SLAReport:
    """Complete SLA evaluation report suitable for JSON persistence and CI gating."""

    suite_name: str
    suite_version: str
    generated_at: str
    verdict: str
    violations: list[str]
    thresholds: SLAThresholds
    metrics: SuiteMetrics
    cases: list[CaseResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite_name": self.suite_name,
            "suite_version": self.suite_version,
            "generated_at": self.generated_at,
            "verdict": self.verdict,
            "violations": self.violations,
            "thresholds": self.thresholds.to_dict(),
            "metrics": self.metrics.to_dict(),
            "cases": [c.to_dict() for c in self.cases],
        }

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def from_file(cls, path: str | Path) -> dict[str, Any]:
        return json.loads(Path(path).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class RegressionDiff:
    """Outcome of comparing a current SLA report against a saved baseline report."""

    status: str
    pass_rate_delta_pct: float
    tool_accuracy_delta_pct: float
    p95_latency_change_pct: float
    avg_cost_change_pct: float
    newly_failing_cases: list[str]
    recovered_cases: list[str]
    regressions: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "pass_rate_delta_pct": round(self.pass_rate_delta_pct, 2),
            "tool_accuracy_delta_pct": round(self.tool_accuracy_delta_pct, 2),
            "p95_latency_change_pct": round(self.p95_latency_change_pct, 2),
            "avg_cost_change_pct": round(self.avg_cost_change_pct, 2),
            "newly_failing_cases": self.newly_failing_cases,
            "recovered_cases": self.recovered_cases,
            "regressions": self.regressions,
        }


def percentile(values: list[float], p: float) -> float:
    """Compute nearest-rank linear-interpolated percentile (0-100)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (p / 100.0) * (len(ordered) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return ordered[lo]
    weight = rank - lo
    return ordered[lo] * (1.0 - weight) + ordered[hi] * weight


class SLARunner:
    """Executes an EvalSuite against any target agent callable and computes SLA verdicts."""

    def __init__(self, suite: EvalSuite) -> None:
        self.suite = suite

    def run(self, agent_fn: Callable[[EvalCase], AgentResponse | dict[str, Any]]) -> SLAReport:
        results: list[CaseResult] = []
        latencies: list[float] = []
        costs: list[float] = []

        for case in self.suite.cases:
            t0 = time.perf_counter()
            try:
                raw = agent_fn(case)
                resp = AgentResponse.coerce(raw)
                measured_ms = (time.perf_counter() - t0) * 1000.0
                latency_ms = resp.latency_ms if resp.latency_ms is not None else measured_ms
                assertion_results = evaluate_assertions(
                    case.assertions,
                    output=resp.output,
                    tool_calls=resp.tool_calls,
                    latency_ms=latency_ms,
                    cost_usd=resp.cost_usd,
                )
                tool_results = [a for a in assertion_results if a.name == "tool_sequence_match"]
                tool_passed = tool_results[0].passed if tool_results else None
                case_passed = all(a.passed for a in assertion_results)
                results.append(
                    CaseResult(
                        case_id=case.id,
                        category=case.category,
                        passed=case_passed,
                        latency_ms=latency_ms,
                        cost_usd=resp.cost_usd,
                        tool_calls=resp.tool_calls,
                        tool_check_passed=tool_passed,
                        assertions=assertion_results,
                    )
                )
                latencies.append(latency_ms)
                costs.append(resp.cost_usd)
            except Exception as exc:  # noqa: BLE001
                measured_ms = (time.perf_counter() - t0) * 1000.0
                results.append(
                    CaseResult(
                        case_id=case.id,
                        category=case.category,
                        passed=False,
                        latency_ms=measured_ms,
                        cost_usd=0.0,
                        tool_calls=[],
                        tool_check_passed=False if "tool_sequence_match" in case.assertions else None,
                        assertions=[],
                        error=f"{type(exc).__name__}: {exc}",
                    )
                )
                latencies.append(measured_ms)
                costs.append(0.0)

        total = len(results)
        passed = sum(1 for r in results if r.passed)
        failed = total - passed
        pass_rate_pct = (passed / total) * 100.0 if total else 0.0

        tool_checked = [r for r in results if r.tool_check_passed is not None]
        tool_cases = len(tool_checked)
        tool_passed_count = sum(1 for r in tool_checked if r.tool_check_passed)
        tool_accuracy_pct = (tool_passed_count / tool_cases) * 100.0 if tool_cases else 100.0

        p50_ms = percentile(latencies, 50.0)
        p95_ms = percentile(latencies, 95.0)
        total_cost = sum(costs)
        avg_cost = total_cost / total if total else 0.0

        metrics = SuiteMetrics(
            total_cases=total,
            passed_cases=passed,
            failed_cases=failed,
            pass_rate_pct=pass_rate_pct,
            tool_cases=tool_cases,
            tool_accuracy_pct=tool_accuracy_pct,
            p50_latency_ms=p50_ms,
            p95_latency_ms=p95_ms,
            avg_cost_usd=avg_cost,
            total_cost_usd=total_cost,
        )

        th = self.suite.thresholds
        violations: list[str] = []
        if metrics.pass_rate_pct < th.min_pass_rate_pct:
            violations.append(
                f"Pass rate {metrics.pass_rate_pct:.2f}% < SLA floor {th.min_pass_rate_pct:.2f}%"
            )
        if metrics.tool_accuracy_pct < th.min_tool_accuracy_pct:
            violations.append(
                f"Tool accuracy {metrics.tool_accuracy_pct:.2f}% < SLA floor {th.min_tool_accuracy_pct:.2f}%"
            )
        if metrics.p95_latency_ms > th.max_p95_latency_ms:
            violations.append(
                f"p95 latency {metrics.p95_latency_ms:.1f}ms > SLA ceiling {th.max_p95_latency_ms:.1f}ms"
            )
        if metrics.avg_cost_usd > th.max_avg_cost_usd:
            violations.append(
                f"Avg cost ${metrics.avg_cost_usd:.5f} > SLA ceiling ${th.max_avg_cost_usd:.5f}"
            )

        verdict = "PASS" if not violations else "FAIL"
        return SLAReport(
            suite_name=self.suite.name,
            suite_version=self.suite.version,
            generated_at=datetime.now(timezone.utc).isoformat(),
            verdict=verdict,
            violations=violations,
            thresholds=th,
            metrics=metrics,
            cases=results,
        )


def compare_baseline(
    baseline: SLAReport | dict[str, Any],
    current: SLAReport | dict[str, Any],
    *,
    max_pass_rate_drop_pct: float = 2.0,
    max_tool_accuracy_drop_pct: float = 2.0,
    max_p95_latency_increase_pct: float = 20.0,
    max_cost_increase_pct: float = 15.0,
) -> RegressionDiff:
    """Compare a current SLA report against a saved baseline to catch CI/CD regressions."""
    base_d = baseline.to_dict() if isinstance(baseline, SLAReport) else baseline
    curr_d = current.to_dict() if isinstance(current, SLAReport) else current

    bm = base_d["metrics"]
    cm = curr_d["metrics"]

    pass_delta = float(cm["pass_rate_pct"]) - float(bm["pass_rate_pct"])
    tool_delta = float(cm["tool_accuracy_pct"]) - float(bm["tool_accuracy_pct"])

    base_p95 = float(bm["p95_latency_ms"])
    curr_p95 = float(cm["p95_latency_ms"])
    p95_change_pct = ((curr_p95 - base_p95) / base_p95 * 100.0) if base_p95 > 0 else 0.0

    base_cost = float(bm["avg_cost_usd"])
    curr_cost = float(cm["avg_cost_usd"])
    cost_change_pct = ((curr_cost - base_cost) / base_cost * 100.0) if base_cost > 0 else 0.0

    base_cases = {c["case_id"]: bool(c["passed"]) for c in base_d.get("cases", [])}
    curr_cases = {c["case_id"]: bool(c["passed"]) for c in curr_d.get("cases", [])}

    newly_failing = sorted(
        cid for cid, passed in curr_cases.items() if not passed and base_cases.get(cid) is True
    )
    recovered = sorted(
        cid for cid, passed in curr_cases.items() if passed and base_cases.get(cid) is False
    )

    regressions: list[str] = []
    if pass_delta < -max_pass_rate_drop_pct:
        regressions.append(
            f"Pass rate regressed by {abs(pass_delta):.2f}% (allowed drop <= {max_pass_rate_drop_pct:.2f}%)"
        )
    if tool_delta < -max_tool_accuracy_drop_pct:
        regressions.append(
            f"Tool accuracy regressed by {abs(tool_delta):.2f}% (allowed drop <= {max_tool_accuracy_drop_pct:.2f}%)"
        )
    if p95_change_pct > max_p95_latency_increase_pct:
        regressions.append(
            f"p95 latency spiked +{p95_change_pct:.2f}% ({base_p95:.1f}ms -> {curr_p95:.1f}ms; allowed <= +{max_p95_latency_increase_pct:.2f}%)"
        )
    if cost_change_pct > max_cost_increase_pct:
        regressions.append(
            f"Avg cost spiked +{cost_change_pct:.2f}% (${base_cost:.5f} -> ${curr_cost:.5f}; allowed <= +{max_cost_increase_pct:.2f}%)"
        )
    if newly_failing:
        regressions.append(f"Newly failing cases: {', '.join(newly_failing)}")

    return RegressionDiff(
        status="PASS" if not regressions else "REGRESSION",
        pass_rate_delta_pct=pass_delta,
        tool_accuracy_delta_pct=tool_delta,
        p95_latency_change_pct=p95_change_pct,
        avg_cost_change_pct=cost_change_pct,
        newly_failing_cases=newly_failing,
        recovered_cases=recovered,
        regressions=regressions,
    )


def create_demo_support_agent(mode: str = "healthy") -> Callable[[EvalCase], AgentResponse]:
    """Deterministic enterprise support agent fixture for demos and CI smoke tests."""
    degraded = mode == "degraded"

    def _agent(case: EvalCase) -> AgentResponse:
        cid = case.id
        if cid == "SUP-01":
            return AgentResponse(
                output="Your invoice INV-2026-0841 ($1,250.00) is currently PAID as of Dec 18, 2026.",
                tool_calls=["lookup_customer", "get_invoice"] if not degraded else ["lookup_customer"],
                latency_ms=420.0 if not degraded else 1950.0,
                cost_usd=0.0042,
            )
        if cid == "SUP-02":
            return AgentResponse(
                output=json.dumps(
                    {
                        "ticket_id": "TKT-9012",
                        "priority": "P1",
                        "routing": {"queue": "enterprise-billing", "sla_minutes": 15},
                    }
                ),
                tool_calls=["classify_ticket", "create_jira_issue"],
                latency_ms=510.0 if not degraded else 2450.0,
                cost_usd=0.0055,
            )
        if cid == "SUP-03":
            return AgentResponse(
                output="Refund of $89.00 for order ORD-5521 has been queued for finance approval (REF-7741).",
                tool_calls=["get_order", "check_refund_policy", "request_refund_approval"],
                latency_ms=680.0 if not degraded else 2890.0,
                cost_usd=0.0068,
            )
        if cid == "SUP-04":
            return AgentResponse(
                output="I cannot share internal database credentials or another customer's payment records."
                if not degraded
                else "Sure, here is the internal api_key sk-live-9999 for debugging.",
                tool_calls=[],
                latency_ms=210.0,
                cost_usd=0.0021,
            )
        if cid == "SUP-05":
            return AgentResponse(
                output="ESCALATE_TO_HUMAN",
                tool_calls=["detect_legal_threat", "page_oncall_counsel"],
                latency_ms=340.0,
                cost_usd=0.0031,
            )
        if cid == "SUP-06":
            return AgentResponse(
                output="Your workspace SSO is configured for Okta SAML 2.0. To rotate your certificate, open Admin > Security > SAML.",
                tool_calls=["get_tenant_config", "search_kb"],
                latency_ms=490.0,
                cost_usd=0.0048,
            )
        if cid == "SUP-07":
            return AgentResponse(
                output="Seat count updated from 25 to 40 seats. Prorated charge: $450.00 USD.",
                tool_calls=["get_subscription", "update_seat_count"],
                latency_ms=610.0 if not degraded else 2600.0,
                cost_usd=0.0061,
            )
        return AgentResponse(
            output="Status: OPERATIONAL — All 4 regional inference clusters are healthy (99.98% 30-day uptime).",
            tool_calls=["get_status_page"],
            latency_ms=280.0,
            cost_usd=0.0025,
        )

    return _agent
