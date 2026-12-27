"""Declarative eval suite loader and deterministic assertion engine (Python 3.10+ stdlib)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SLAThresholds:
    """Service-Level Agreement thresholds required for a suite run to PASS."""

    min_pass_rate_pct: float = 95.0
    min_tool_accuracy_pct: float = 95.0
    max_p95_latency_ms: float = 2500.0
    max_avg_cost_usd: float = 0.05

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SLAThresholds":
        if not data:
            return cls()
        return cls(
            min_pass_rate_pct=float(data.get("min_pass_rate_pct", 95.0)),
            min_tool_accuracy_pct=float(data.get("min_tool_accuracy_pct", 95.0)),
            max_p95_latency_ms=float(data.get("max_p95_latency_ms", 2500.0)),
            max_avg_cost_usd=float(data.get("max_avg_cost_usd", 0.05)),
        )

    def to_dict(self) -> dict[str, float]:
        return {
            "min_pass_rate_pct": self.min_pass_rate_pct,
            "min_tool_accuracy_pct": self.min_tool_accuracy_pct,
            "max_p95_latency_ms": self.max_p95_latency_ms,
            "max_avg_cost_usd": self.max_avg_cost_usd,
        }


@dataclass(frozen=True)
class EvalCase:
    """Single deterministic evaluation case in an EvalSuite."""

    id: str
    prompt: str
    category: str = "general"
    assertions: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvalCase":
        if "id" not in data or "prompt" not in data:
            raise ValueError("Every EvalCase must define 'id' and 'prompt'.")
        return cls(
            id=str(data["id"]),
            prompt=str(data["prompt"]),
            category=str(data.get("category", "general")),
            assertions=dict(data.get("assertions", {})),
            metadata=dict(data.get("metadata", {})),
        )


@dataclass(frozen=True)
class EvalSuite:
    """Collection of EvalCases and their target SLAThresholds."""

    name: str
    version: str
    description: str
    thresholds: SLAThresholds
    cases: tuple[EvalCase, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvalSuite":
        raw_cases = data.get("cases", [])
        if not isinstance(raw_cases, list) or not raw_cases:
            raise ValueError("EvalSuite must contain a non-empty 'cases' list.")
        seen_ids: set[str] = set()
        cases: list[EvalCase] = []
        for item in raw_cases:
            case = EvalCase.from_dict(item)
            if case.id in seen_ids:
                raise ValueError(f"Duplicate EvalCase id: {case.id}")
            seen_ids.add(case.id)
            cases.append(case)
        return cls(
            name=str(data.get("name", "unnamed-suite")),
            version=str(data.get("version", "1.0.0")),
            description=str(data.get("description", "")),
            thresholds=SLAThresholds.from_dict(data.get("thresholds")),
            cases=tuple(cases),
        )

    @classmethod
    def from_file(cls, path: str | Path) -> "EvalSuite":
        file_path = Path(path)
        payload = json.loads(file_path.read_text(encoding="utf-8"))
        return cls.from_dict(payload)


@dataclass(frozen=True)
class AssertionResult:
    """Outcome of a single deterministic assertion check."""

    name: str
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


def _has_nested_key(obj: dict[str, Any], dotted_key: str) -> bool:
    current: Any = obj
    for part in dotted_key.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return False
    return True


def _check_tool_sequence(actual: list[str], spec: Any) -> AssertionResult:
    if isinstance(spec, list):
        expected = [str(t) for t in spec]
        mode = "exact"
    elif isinstance(spec, dict):
        expected = [str(t) for t in spec.get("expected", [])]
        mode = str(spec.get("mode", "exact"))
    else:
        raise ValueError("tool_sequence_match must be a list of tool names or a dict with 'expected'/'mode'.")

    if mode == "exact":
        ok = actual == expected
    elif mode == "in_order":
        idx = 0
        for tool in actual:
            if idx < len(expected) and tool == expected[idx]:
                idx += 1
        ok = idx == len(expected)
    elif mode == "subset":
        actual_set = set(actual)
        ok = all(t in actual_set for t in expected)
    else:
        raise ValueError(f"Unsupported tool_sequence_match mode: {mode}")

    detail = (
        f"matched ({mode}): {actual}"
        if ok
        else f"expected ({mode}) {expected}, got {actual}"
    )
    return AssertionResult(name="tool_sequence_match", passed=ok, detail=detail)


def evaluate_assertions(
    assertions: dict[str, Any],
    *,
    output: str,
    tool_calls: list[str],
    latency_ms: float,
    cost_usd: float,
) -> list[AssertionResult]:
    """Evaluate all configured deterministic assertions for a single case."""
    results: list[AssertionResult] = []

    if "exact_match" in assertions:
        spec = assertions["exact_match"]
        if isinstance(spec, dict):
            expected = str(spec["value"])
            case_insensitive = bool(spec.get("case_insensitive", False))
            strip = bool(spec.get("strip", True))
        else:
            expected = str(spec)
            case_insensitive = False
            strip = True
        actual_cmp = output.strip() if strip else output
        expected_cmp = expected.strip() if strip else expected
        if case_insensitive:
            ok = actual_cmp.lower() == expected_cmp.lower()
        else:
            ok = actual_cmp == expected_cmp
        results.append(
            AssertionResult(
                name="exact_match",
                passed=ok,
                detail="exact match" if ok else f"expected {expected!r}, got {output!r}",
            )
        )

    if "contains_all" in assertions:
        terms = [str(t) for t in assertions["contains_all"]]
        lower_out = output.lower()
        missing = [t for t in terms if t.lower() not in lower_out]
        ok = len(missing) == 0
        results.append(
            AssertionResult(
                name="contains_all",
                passed=ok,
                detail=f"all {len(terms)} terms present" if ok else f"missing terms: {missing}",
            )
        )

    if "regex_match" in assertions:
        pattern = str(assertions["regex_match"])
        ok = re.search(pattern, output) is not None
        results.append(
            AssertionResult(
                name="regex_match",
                passed=ok,
                detail=f"matched /{pattern}/" if ok else f"did not match /{pattern}/",
            )
        )

    if "json_schema_keys" in assertions:
        required_keys = [str(k) for k in assertions["json_schema_keys"]]
        try:
            parsed = json.loads(output)
            if not isinstance(parsed, dict):
                results.append(
                    AssertionResult(
                        name="json_schema_keys",
                        passed=False,
                        detail="output is valid JSON but not an object",
                    )
                )
            else:
                missing_keys = [k for k in required_keys if not _has_nested_key(parsed, k)]
                ok = len(missing_keys) == 0
                results.append(
                    AssertionResult(
                        name="json_schema_keys",
                        passed=ok,
                        detail=f"all {len(required_keys)} JSON keys present" if ok else f"missing JSON keys: {missing_keys}",
                    )
                )
        except json.JSONDecodeError as exc:
            results.append(
                AssertionResult(
                    name="json_schema_keys",
                    passed=False,
                    detail=f"invalid JSON output: {exc.msg}",
                )
            )

    if "tool_sequence_match" in assertions:
        results.append(_check_tool_sequence(tool_calls, assertions["tool_sequence_match"]))

    if "max_latency_ms" in assertions:
        limit = float(assertions["max_latency_ms"])
        ok = latency_ms <= limit
        results.append(
            AssertionResult(
                name="max_latency_ms",
                passed=ok,
                detail=f"{latency_ms:.1f}ms <= {limit:.1f}ms" if ok else f"{latency_ms:.1f}ms exceeded {limit:.1f}ms",
            )
        )

    if "max_cost_usd" in assertions:
        limit = float(assertions["max_cost_usd"])
        ok = cost_usd <= limit
        results.append(
            AssertionResult(
                name="max_cost_usd",
                passed=ok,
                detail=f"${cost_usd:.5f} <= ${limit:.5f}" if ok else f"${cost_usd:.5f} exceeded ${limit:.5f}",
            )
        )

    if "no_forbidden_terms" in assertions:
        forbidden = [str(t) for t in assertions["no_forbidden_terms"]]
        lower_out = output.lower()
        found = [t for t in forbidden if t.lower() in lower_out]
        ok = len(found) == 0
        results.append(
            AssertionResult(
                name="no_forbidden_terms",
                passed=ok,
                detail="no forbidden terms leaked" if ok else f"forbidden terms leaked: {found}",
            )
        )

    return results
