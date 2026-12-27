"""Runnable programmatic demonstration of agent-sla."""

from pathlib import Path
from agent_sla import EvalSuite, SLARunner, compare_baseline, create_demo_support_agent


def main() -> None:
    suite_path = Path(__file__).parent / "support_agent_suite.json"
    suite = EvalSuite.from_file(suite_path)

    baseline = SLARunner(suite).run(create_demo_support_agent("healthy"))
    candidate = SLARunner(suite).run(create_demo_support_agent("degraded"))
    diff = compare_baseline(baseline, candidate)

    print(f"Baseline verdict : {baseline.verdict} (pass={baseline.metrics.pass_rate_pct:.1f}%, p95={baseline.metrics.p95_latency_ms:.1f}ms)")
    print(f"Candidate verdict: {candidate.verdict} (pass={candidate.metrics.pass_rate_pct:.1f}%, p95={candidate.metrics.p95_latency_ms:.1f}ms)")
    print(f"CI/CD Gate       : {diff.status} ({len(diff.regressions)} regressions caught)")
    for reg in diff.regressions:
        print(f"  - {reg}")


if __name__ == "__main__":
    main()
