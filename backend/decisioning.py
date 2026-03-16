from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple


@dataclass(frozen=True)
class RubricConfig:
    # Score bands (0..4)
    strong_hire_min: float = 3.3
    hire_min: float = 2.8
    borderline_min: float = 2.6

    # Weights for overall (sum doesn't need to be 1; we normalize)
    w_technical_depth: float = 0.22
    w_correctness: float = 0.30
    w_tradeoffs: float = 0.18
    w_communication: float = 0.15
    w_role_fit: float = 0.15

    # Gates (hard fail thresholds)
    gate_correctness_min: float = 2.0
    gate_role_fit_min: float = 2.0
    gate_truthfulness_min: float = 2.0  # optional if provided


def _get_num(d: Dict[str, Any], key: str, default: float = 2.0) -> float:
    try:
        v = d.get(key, default)
        return float(v)
    except Exception:
        return float(default)


def compute_weighted_overall(rubric: Dict[str, Any], cfg: RubricConfig) -> float:
    td = _get_num(rubric, "technical_depth")
    co = _get_num(rubric, "correctness")
    tr = _get_num(rubric, "tradeoffs")
    cm = _get_num(rubric, "communication")
    rf = _get_num(rubric, "role_fit")
    wsum = cfg.w_technical_depth + cfg.w_correctness + cfg.w_tradeoffs + cfg.w_communication + cfg.w_role_fit
    if wsum <= 0:
        return (td + co + tr + cm + rf) / 5.0
    score = (
        td * cfg.w_technical_depth
        + co * cfg.w_correctness
        + tr * cfg.w_tradeoffs
        + cm * cfg.w_communication
        + rf * cfg.w_role_fit
    ) / wsum
    # Clamp
    return max(0.0, min(4.0, score))


def evaluate_gates(rubric: Dict[str, Any], cfg: RubricConfig) -> List[str]:
    gates: List[str] = []
    if _get_num(rubric, "correctness") < cfg.gate_correctness_min:
        gates.append("correctness_gate")
    if _get_num(rubric, "role_fit") < cfg.gate_role_fit_min:
        gates.append("role_fit_gate")
    if "truthfulness" in rubric and _get_num(rubric, "truthfulness") < cfg.gate_truthfulness_min:
        gates.append("truthfulness_gate")
    return gates


def decision_band(overall: float, gates: List[str], cfg: RubricConfig) -> str:
    if gates:
        return "no_hire"
    if overall >= cfg.strong_hire_min:
        return "strong_hire"
    if overall >= cfg.hire_min:
        return "hire"
    if overall >= cfg.borderline_min:
        return "borderline"
    return "no_hire"


def aggregate_session(scores: List[Dict[str, Any]], cfg: RubricConfig) -> Dict[str, Any]:
    # Aggregate using per-answer rubric if present.
    per: List[Dict[str, Any]] = []
    for s in scores:
        r = None
        if isinstance(s, dict):
            inner = s.get("result") if "result" in s else s
            if isinstance(inner, dict):
                r = inner.get("rubric")
                if not isinstance(r, dict):
                    r = None
        if not r:
            continue
        gates = evaluate_gates(r, cfg)
        overall = compute_weighted_overall(r, cfg)
        per.append({"overall": overall, "gates": gates, "rubric": r})

    if not per:
        return {"decision": "unknown", "overall": None, "gates": [], "n": 0}

    # Rolling average overall
    avg = sum(p["overall"] for p in per) / float(len(per))
    # Any gate triggers => fail (conservative)
    all_gates: List[str] = []
    for p in per:
        all_gates.extend(p["gates"])
    uniq_gates = sorted(set(all_gates))
    dec = decision_band(avg, uniq_gates, cfg)
    return {
        "decision": dec,
        "overall": round(avg, 2),
        "gates": uniq_gates,
        "n": len(per),
    }

