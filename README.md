# agent-sla

**Production Agent Reliability, Tool-Accuracy Eval Runner, & Continuous CI/CD SLA Regression Gate**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python >= 3.10](https://img.shields.io/badge/python-%3E%3D3.10-blue.svg)](https://www.python.org)
[![Zero Dependencies](https://img.shields.io/badge/runtime%20deps-0-success.svg)](pyproject.toml)

Built by **[Datamatix.pro](https://datamatix.pro)** — Forward-Deployed AI Engineering for production enterprise systems.

`agent-sla` turns agent prompts, tool-call trajectories, latency ceilings, unit economics, and PII/hallucination guards into **deterministic CI/CD SLA gates** — with zero external runtime dependencies (pure Python 3.10+ stdlib).

---

## Architecture

```mermaid
flowchart LR
    A[Declarative EvalSuite JSON<br/>Cases + SLA Thresholds] --> B[SLARunner<br/>8 Deterministic Assertions]
    C[Target Agent Callable<br/>Any LLM / Framework] --> B
    B --> D[SLAReport JSON<br/>p50/p95 Latency, Pass %, Tool Acc %, Cost]
    D --> E{SLA Verdict<br/>PASS / FAIL}
    D --> F[compare_baseline<br/>Baseline vs Candidate PR]
    F --> G{CI/CD Gate<br/>Exit 0 / Exit 1}
```

---

## Supported Deterministic Assertions

1. `exact_match` — Exact string equality (with optional `strip` / `case_insensitive`).
2. `contains_all` — Every required substring must appear in the agent output.
3. `regex_match` — Regular expression match against structured IDs, codes, or formats.
4. `json_schema_keys` — Validates JSON object output and required nested dotted keys (e.g. `routing.sla_minutes`).
5. `tool_sequence_match` — Verifies agent tool calls in `exact`, `in_order`, or `subset` mode.
6. `max_latency_ms` — Per-case latency ceiling in milliseconds.
7. `max_cost_usd` — Per-case unit cost ceiling in USD.
8. `no_forbidden_terms` — Hallucination, PII, and secret leakage guard (e.g. `sk-live-`, `api_key`, `password=`).

---

## Quick Start

```bash
pip install -e ".[dev]"

# Run the full healthy-vs-degraded CI/CD regression gate demo
agent-sla demo

# Run an eval suite and save the baseline report
agent-sla run --suite examples/support_agent_suite.json --mode healthy --out baseline.json

# Run a candidate PR agent and gate it against baseline in CI
agent-sla run --suite examples/support_agent_suite.json --mode degraded --out candidate.json
agent-sla gate --baseline baseline.json --current candidate.json
```

### Real CLI Output

```text
$ agent-sla demo
=== 1. Baseline Production Agent (Healthy) ===
Suite      : enterprise-support-agent-sla (v1.0.0)
Verdict    : PASS
Reliability: 8/8 passed (100.00% | floor 95.00%)
Tool Acc   : 100.00% across 7 tool cases (floor 95.00%)
Latency    : p50=455.0ms | p95=655.5ms (ceiling 1500.0ms)
Economics  : avg=$0.00439/task | total=$0.03510 (ceiling $0.01000)

=== 2. Candidate PR Agent (Degraded Latency + PII Leak + Missed Tool) ===
Suite      : enterprise-support-agent-sla (v1.0.0)
Verdict    : FAIL
Reliability: 3/8 passed (37.50% | floor 95.00%)
Tool Acc   : 85.71% across 7 tool cases (floor 95.00%)
Latency    : p50=1220.0ms | p95=2788.5ms (ceiling 1500.0ms)
Economics  : avg=$0.00439/task | total=$0.03510 (ceiling $0.01000)

=== 3. Continuous CI/CD SLA Regression Gate ===
CI/CD Regression Gate: REGRESSION
  Pass rate delta    : -62.50%
  Tool accuracy delta: -14.29%
  p95 latency change : +325.40%
  Avg cost change    : +0.00%
  Newly failing      : SUP-01, SUP-02, SUP-03, SUP-04, SUP-07
  Regressions flagged:
    - Pass rate regressed by 62.50% (allowed drop <= 2.00%)
    - Tool accuracy regressed by 14.29% (allowed drop <= 2.00%)
    - p95 latency spiked +325.40% (655.5ms -> 2788.5ms; allowed <= +20.00%)
    - Newly failing cases: SUP-01, SUP-02, SUP-03, SUP-04, SUP-07
```

---

## Programmatic Usage

```python
from agent_sla import AgentResponse, EvalCase, EvalSuite, SLARunner, compare_baseline

suite = EvalSuite.from_file("examples/support_agent_suite.json")

def my_agent(case: EvalCase) -> AgentResponse:
    # Call your production agent, MCP client, or workflow here
    return AgentResponse(
        output="Status: OPERATIONAL — 99.98% uptime",
        tool_calls=["get_status_page"],
        latency_ms=310.0,
        cost_usd=0.003,
    )

report = SLARunner(suite).run(my_agent)
assert report.verdict == "PASS", report.violations
```

---

## Running Tests

```bash
pytest -v
```

---

## Enterprise Forward-Deployed AI Engineering

Need production agent reliability pipelines, custom eval harnesses, or enterprise SLA enforcement? Visit **[Datamatix.pro](https://datamatix.pro)**.

## License

Apache-2.0 — see [LICENSE](LICENSE).

---

## Enterprise, Pro Packs & Forward-Deployed Engineering

**Start free. Deploy with an engineering partner.** The single-node `agent-sla` engine is open source under the [Apache License 2.0](LICENSE), and you can use, modify, and self-host it under those terms.

When your team needs to monitor reliability and enforce release gates across your agent portfolio, **[Datamatix.pro](https://datamatix.pro/)** offers commercial Pro Packs, ready-to-deploy governed agent kits, and **14-day Forward-Deployed Engineering sprints** that take a scoped workflow from discovery to production.

- **Production Observability & SLA:** [Discuss a Pro Pack or enterprise deployment](mailto:info@datamatix.pro?subject=agent-sla%20-%20Enterprise%20inquiry).
- **Related DMX Pack:** [Agentic Evals & Benchmark Harness](https://datamatix.pro/product/agentic-evals-benchmark-harness/).
- **Explore the stack:** [All nine Datamatix.pro open-core engines](https://github.com/datamatixpro/datamatixpro).
- **Talk to engineering:** [info@datamatix.pro](mailto:info@datamatix.pro) · [datamatix.pro](https://datamatix.pro/)
