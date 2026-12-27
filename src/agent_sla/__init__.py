"""agent-sla: Production Agent Reliability, Tool-Accuracy Eval Runner & CI/CD SLA Gate."""

from .runner import (
    AgentResponse,
    CaseResult,
    RegressionDiff,
    SLAReport,
    SLARunner,
    SuiteMetrics,
    compare_baseline,
    create_demo_support_agent,
)
from .suite import (
    AssertionResult,
    EvalCase,
    EvalSuite,
    SLAThresholds,
    evaluate_assertions,
)

__all__ = [
    "AgentResponse",
    "AssertionResult",
    "CaseResult",
    "EvalCase",
    "EvalSuite",
    "RegressionDiff",
    "SLAReport",
    "SLARunner",
    "SLAThresholds",
    "SuiteMetrics",
    "compare_baseline",
    "create_demo_support_agent",
    "evaluate_assertions",
]

__version__ = "0.1.0"
