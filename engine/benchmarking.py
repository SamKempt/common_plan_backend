from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional


NEUTRAL_SCORE = 70.0
MISSING_LIMIT_SCORE = 0.0
INCOMPLETE_DATA_SCORE = 40.0
SERVICE_KEYS = ("pcp", "specialist", "generic_rx", "urgent_care", "er")


def _clamp_score(value: float) -> float:
    return round(max(0.0, min(100.0, float(value))), 1)


def _number(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def affordability_scores(total_costs: Iterable[Any]) -> List[float]:
    """Normalize expected annual costs within the current market result set."""
    costs = [_number(cost) for cost in total_costs]
    valid = [cost for cost in costs if cost is not None]
    if not valid:
        return [NEUTRAL_SCORE for _ in costs]

    low = min(valid)
    high = max(valid)
    if low == high:
        return [NEUTRAL_SCORE for _ in costs]

    return [
        _clamp_score(100.0 - ((cost - low) / (high - low) * 100.0))
        if cost is not None
        else NEUTRAL_SCORE
        for cost in costs
    ]


def _lower_is_better(value: Any, upper_bound: float) -> float:
    amount = _number(value)
    if amount is None:
        return NEUTRAL_SCORE
    return _clamp_score(100.0 - (max(0.0, amount) / upper_bound * 100.0))


def _benefit_score(cell: Any) -> float:
    if not isinstance(cell, dict):
        return INCOMPLETE_DATA_SCORE
    if cell.get("not_covered") is True or cell.get("covered") is False:
        return 20.0
    if cell.get("covered") is None:
        return INCOMPLETE_DATA_SCORE

    # Missing cost-sharing values are common in normalized Marketplace data.
    # Treat unknown values neutrally instead of guessing that care is free.
    components: List[float] = []
    copay = _number(cell.get("copay"))
    coinsurance = _number(cell.get("coinsurance"))
    if copay is not None:
        components.append(_lower_is_better(copay, 100.0))
    if coinsurance is not None:
        components.append(_lower_is_better(coinsurance, 1.0))
    if not components:
        components.append(NEUTRAL_SCORE)

    score = sum(components) / len(components)
    if cell.get("requires_deductible") is True:
        # A low copay after the deductible is not first-dollar coverage.
        # Cap deductible-gated benefits so "No Charge After Deductible"
        # cannot score like a true "No Charge" benefit.
        score = min(score, 45.0)
    return _clamp_score(score)


def _limit_score(value: Any, *, allow_zero: bool = False) -> float:
    limit = _number(value)
    if limit is None or limit < 0 or (limit == 0 and not allow_zero):
        return MISSING_LIMIT_SCORE
    return _lower_is_better(limit, 10000.0)


def _deductible_available(plan: Dict[str, Any]) -> bool:
    if "deductible_available" in plan:
        return plan.get("deductible_available") is True
    deductible = _number(plan.get("deductible"))
    return deductible is not None and deductible >= 0


def coverage_assessment(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Return an MVP coverage score with conservative missing-data treatment."""
    warnings = []
    deductible = _number(plan.get("deductible"))
    moop = _number(plan.get("moop"))
    deductible_available = _deductible_available(plan)
    if not deductible_available:
        warnings.append(
            "Deductible unavailable; coverage benchmark applies a conservative penalty."
        )
    if moop is None or moop <= 0:
        warnings.append(
            "MOOP unavailable; coverage benchmark applies a conservative penalty."
        )

    benefits = plan.get("benefits") or {}
    service_scores = []
    for service in SERVICE_KEYS:
        benefit = benefits.get(service) or {}
        service_scores.append(_benefit_score(benefit.get("in_network")))

    completeness = 100.0 if not warnings else INCOMPLETE_DATA_SCORE
    score = (
        0.35
        * _limit_score(
            plan.get("deductible"), allow_zero=deductible_available
        )
        + 0.35 * _limit_score(plan.get("moop"))
        + 0.25 * (sum(service_scores) / len(service_scores))
        + 0.05 * completeness
    )
    return {"score": _clamp_score(score), "warnings": warnings}


def coverage_score(plan: Dict[str, Any]) -> float:
    return coverage_assessment(plan)["score"]


def quality_score(plan: Dict[str, Any]) -> float:
    # Placeholder until a dedicated Marketplace quality dataset is integrated.
    # Accept common normalized rating names if ingestion begins providing one.
    for key in ("quality_score", "quality_rating", "star_rating", "rating"):
        rating = _number(plan.get(key))
        if rating is not None:
            return _clamp_score(rating * 20.0 if rating <= 5.0 else rating)
    return NEUTRAL_SCORE


def access_score(plan: Dict[str, Any]) -> float:
    plan_type = str(plan.get("type") or "").upper()
    if "PPO" in plan_type:
        return 90.0
    if "EPO" in plan_type:
        return 80.0
    if "HMO" in plan_type:
        return 65.0
    return NEUTRAL_SCORE


def overall_score(
    affordability: float, coverage: float, quality: float, access: float
) -> float:
    return _clamp_score(
        0.45 * affordability + 0.30 * coverage + 0.15 * quality + 0.10 * access
    )


def _minimum_plan_index(plans: List[Dict[str, Any]], field: str) -> Optional[int]:
    candidates = [
        (index, value)
        for index, plan in enumerate(plans)
        if (value := _number(plan.get(field))) is not None
    ]
    return min(candidates, key=lambda item: item[1])[0] if candidates else None


def apply_benchmarks(
    results: List[Dict[str, Any]], plans: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Add benchmark fields to simulator rows without changing simulator output."""
    if not results:
        return results

    affordability = affordability_scores(row.get("total_cost") for row in results)
    plan_by_id = {plan.get("plan_id"): plan for plan in plans}

    for index, row in enumerate(results):
        plan = plan_by_id.get(row.get("plan_id"), {})
        coverage = coverage_assessment(plan)
        quality = quality_score(plan)
        access = access_score(plan)
        row.update(
            {
                "affordability_score": affordability[index],
                "coverage_score": coverage["score"],
                "quality_score": quality,
                "access_score": access,
                "overall_score": overall_score(
                    affordability[index], coverage["score"], quality, access
                ),
                "benchmark_label": "Balanced Value",
                "benchmark_reasons": list(coverage["warnings"]),
                "benchmark_warnings": list(coverage["warnings"]),
            }
        )

    lowest_cost_index = min(
        range(len(results)), key=lambda index: results[index].get("total_cost", 0)
    )
    best_coverage_index = max(
        range(len(results)), key=lambda index: results[index]["coverage_score"]
    )
    best_overall_index = max(
        range(len(results)), key=lambda index: results[index]["overall_score"]
    )
    downside_index = _minimum_plan_index(
        [plan_by_id.get(row.get("plan_id"), {}) for row in results], "moop"
    )

    results[lowest_cost_index]["benchmark_reasons"].append(
        "Lowest expected annual cost in this result set."
    )
    results[best_coverage_index]["benchmark_reasons"].append(
        "Strongest modeled coverage score in this result set."
    )
    results[best_overall_index]["benchmark_reasons"].append(
        "Highest weighted benchmark score in this result set."
    )
    if downside_index is not None:
        results[downside_index]["benchmark_reasons"].append(
            "Lowest maximum out-of-pocket limit in this result set."
        )

    for index, row in enumerate(results):
        if index == best_overall_index:
            row["benchmark_label"] = "Best Overall"
        elif index == lowest_cost_index:
            row["benchmark_label"] = "Lowest Expected Cost"
        elif index == best_coverage_index:
            row["benchmark_label"] = "Best Coverage"
        elif index == downside_index:
            row["benchmark_label"] = "Best Downside Protection"
        elif row["affordability_score"] >= 80.0:
            row["benchmark_label"] = "Budget Pick"

        row["benchmark_reasons"].append(
            f"Overall score blends affordability ({row['affordability_score']:.1f}), "
            f"coverage ({row['coverage_score']:.1f}), quality ({row['quality_score']:.1f}), "
            f"and access ({row['access_score']:.1f})."
        )

    return results
