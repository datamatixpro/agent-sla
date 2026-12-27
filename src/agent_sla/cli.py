"""CLI entry point for agent-sla (run, gate, demo)."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any

from .runner import SLAReport, SLARunner, compare_baseline, create_demo_support_agent
from .suite import EvalSuite


def _load_agent_callable(spec: str) -> Any:
    if ":" not in spec:
        raise ValueError("Agent spec must be in 'module.path:callable_name' format.")
    mod_name, attr_name = spec.split(":", 1)
    module = importlib.import_module(mod_name)
    return getattr(module, attr_name)


def _print_report(report: SLAReport) -> None:
    m = report.metrics
    print(f"Suite      : {report.suite_name} (v{report.suite_version})")
    print(f"Verdict    : {report.verdict}")
    print(
        f"Reliability: {m.passed_cases}/{m.total_cases} passed ({m.pass_rate_pct:.2f}% | floor {report.thresholds.min_pass_rate_pct:.2f}%)"
    )
    print(
        f"Tool Acc   : {m.tool_accuracy_pct:.2f}% across {m.tool_cases} tool cases (floor {report.thresholds.min_tool_accuracy_pct:.2f}%)"
    )
    print(
        f"Latency    : p50={m.p50_latency_ms:.1f}ms | p95={m.p95_latency_ms:.1f}ms (ceiling {report.thresholds.max_p95_latency_ms:.1f}ms)"
    )
    print(
        f"Economics  : avg=${m.avg_cost_usd:.5f}/task | total=${m.total_cost_usd:.5f} (ceiling ${report.thresholds.max_avg_cost_usd:.5f})"
    )
    print("")
    print(f"{'CASE ID':<10} {'STATUS':<7} {'LATENCY':>10} {'COST':>10} {'TOOLS':<8} DETAILS")
    print("-" * 88)
    for c in report.cases:
        status = "PASS" if c.passed else "FAIL"
        tool_tag = "n/a" if c.tool_check_passed is None else ("OK" if c.tool_check_passed else "MISS")
        failed_details = [f"{a.name}: {a.detail}" for a in c.assertions if not a.passed]
        detail_str = c.error or ("; ".join(failed_details) if failed_details else f"{len(c.assertions)} checks ok")
        print(
            f"{c.case_id:<10} {status:<7} {c.latency_ms:>8.1f}ms ${c.cost_usd:>8.5f} {tool_tag:<8} {detail_str}"
        )
    if report.violations:
        print("")
        print("SLA Violations:")
        for v in report.violations:
            print(f"  - {v}")


def _print_diff(diff: Any) -> None:
    print(f"CI/CD Regression Gate: {diff.status}")
    print(f"  Pass rate delta    : {diff.pass_rate_delta_pct:+.2f}%")
    print(f"  Tool accuracy delta: {diff.tool_accuracy_delta_pct:+.2f}%")
    print(f"  p95 latency change : {diff.p95_latency_change_pct:+.2f}%")
    print(f"  Avg cost change    : {diff.avg_cost_change_pct:+.2f}%")
    if diff.newly_failing_cases:
        print(f"  Newly failing      : {', '.join(diff.newly_failing_cases)}")
    if diff.recovered_cases:
        print(f"  Recovered cases    : {', '.join(diff.recovered_cases)}")
    if diff.regressions:
        print("  Regressions flagged:")
        for r in diff.regressions:
            print(f"    - {r}")


def cmd_run(args: argparse.Namespace) -> int:
    suite = EvalSuite.from_file(args.suite)
    if args.agent:
        agent_fn = _load_agent_callable(args.agent)
    else:
        agent_fn = create_demo_support_agent(mode=args.mode)

    report = SLARunner(suite).run(agent_fn)
    if args.out:
        report.save(args.out)

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        _print_report(report)
    return 0 if report.verdict == "PASS" else 1


def cmd_gate(args: argparse.Namespace) -> int:
    baseline = SLAReport.from_file(args.baseline)
    current = SLAReport.from_file(args.current)
    diff = compare_baseline(
        baseline,
        current,
        max_pass_rate_drop_pct=args.max_pass_drop,
        max_tool_accuracy_drop_pct=args.max_tool_drop,
        max_p95_latency_increase_pct=args.max_latency_spike_pct,
        max_cost_increase_pct=args.max_cost_spike_pct,
    )
    if args.json:
        print(json.dumps(diff.to_dict(), indent=2))
    else:
        _print_diff(diff)
    return 0 if diff.status == "PASS" else 1


def cmd_demo(args: argparse.Namespace) -> int:
    default_suite = Path(__file__).resolve().parents[2] / "examples" / "support_agent_suite.json"
    suite_path = Path(args.suite) if args.suite else default_suite
    suite = EvalSuite.from_file(suite_path)

    print("=== 1. Baseline Production Agent (Healthy) ===")
    baseline_report = SLARunner(suite).run(create_demo_support_agent("healthy"))
    _print_report(baseline_report)

    print("\n=== 2. Candidate PR Agent (Degraded Latency + PII Leak + Missed Tool) ===")
    degraded_report = SLARunner(suite).run(create_demo_support_agent("degraded"))
    _print_report(degraded_report)

    print("\n=== 3. Continuous CI/CD SLA Regression Gate ===")
    diff = compare_baseline(baseline_report, degraded_report)
    _print_diff(diff)

    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        baseline_report.save(out / "baseline.json")
        degraded_report.save(out / "candidate.json")
        print(f"\nSaved baseline.json and candidate.json to {out}")

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-sla",
        description="Production Agent Reliability, Tool-Accuracy Eval Runner, & CI/CD SLA Regression Gate (https://datamatix.pro)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run an eval suite and compute SLA verdict")
    p_run.add_argument("--suite", required=True, help="Path to eval suite JSON file")
    p_run.add_argument("--agent", help="Python callable in 'module:function' format (defaults to built-in demo agent)")
    p_run.add_argument("--mode", choices=["healthy", "degraded"], default="healthy", help="Built-in demo agent mode")
    p_run.add_argument("--out", help="Optional path to save JSON report")
    p_run.add_argument("--json", action="store_true", help="Print JSON output")
    p_run.set_defaults(func=cmd_run)

    p_gate = sub.add_parser("gate", help="Compare current report against baseline for CI/CD regression gating")
    p_gate.add_argument("--baseline", required=True, help="Path to baseline report JSON")
    p_gate.add_argument("--current", required=True, help="Path to current report JSON")
    p_gate.add_argument("--max-pass-drop", type=float, default=2.0, help="Max allowed pass rate drop %% (default: 2.0)")
    p_gate.add_argument("--max-tool-drop", type=float, default=2.0, help="Max allowed tool accuracy drop %% (default: 2.0)")
    p_gate.add_argument("--max-latency-spike-pct", type=float, default=20.0, help="Max allowed p95 latency increase %% (default: 20.0)")
    p_gate.add_argument("--max-cost-spike-pct", type=float, default=15.0, help="Max allowed avg cost increase %% (default: 15.0)")
    p_gate.add_argument("--json", action="store_true", help="Print JSON output")
    p_gate.set_defaults(func=cmd_gate)

    p_demo = sub.add_parser("demo", help="Run end-to-end healthy vs degraded SLA regression demo")
    p_demo.add_argument("--suite", help="Optional path to custom suite JSON")
    p_demo.add_argument("--out-dir", help="Optional directory to save baseline.json and candidate.json")
    p_demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
