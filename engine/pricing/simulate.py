from typing import Any, Dict, Optional

# V1 assumptions (module-level "policy")
NOT_COVERED_COUNTS_TOWARD_MOOP = False
SIMULATION_MOOP_FALLBACK = 999999.0
MOOP_FALLBACK_WARNING = (
    "MOOP unavailable; estimate uses an uncapped/high-cap fallback for "
    "out-of-pocket exposure."
)

# A stable iteration order helps reproducibility / debugging.
DEFAULT_SERVICE_ORDER = ["pcp", "specialist", "generic_rx", "urgent_care", "er"]


def _f(x: Any, default: float = 0.0) -> float:
    try:
        if x is None:
            return default
        return float(x)
    except (TypeError, ValueError):
        return default


def _get_benefit_cell(
    plan: Dict[str, Any], service_key: str, tier: str
) -> Dict[str, Any]:
    """
    Returns the normalized benefit tier cell dict for a given service/tier.
    If missing, returns a conservative "not covered" cell.
    """
    benefits = plan.get("benefits") or {}
    svc = benefits.get(service_key) or {}
    cell = svc.get(tier)

    if isinstance(cell, dict):
        return cell

    # Conservative fallback
    return {
        "covered": False,
        "not_covered": True,
        "copay": None,
        "coinsurance": None,
        "requires_deductible": True,
        "display": "Missing benefit",
    }


def _simulation_moop(raw_moop: Any) -> (float, bool):
    moop = _f(raw_moop, 0.0)
    if moop <= 0:
        return SIMULATION_MOOP_FALLBACK, True
    return moop, False


def _benefit_data_unavailable(cell: Dict[str, Any]) -> bool:
    return (
        cell.get("display") in {"Missing benefit", "Unknown"}
        or not isinstance(cell.get("covered"), bool)
    )


def _is_covered(cell: Dict[str, Any]) -> bool:
    # Treat not_covered as authoritative.
    if bool(cell.get("not_covered", False)):
        return False
    return bool(cell.get("covered", True))


def _coerce_cost_sharing(cell: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalize None -> 0 and clamp basic bounds.
    """
    copay = _f(cell.get("copay"), 0.0)
    coins = _f(cell.get("coinsurance"), 0.0)
    if coins < 0.0:
        coins = 0.0
    if coins > 1.0:
        coins = 1.0
    if copay < 0.0:
        copay = 0.0

    return {
        "covered": _is_covered(cell),
        "requires_deductible": bool(cell.get("requires_deductible", True)),
        "copay": copay,
        "coinsurance": coins,
        "display": str(cell.get("display") or ""),
        "not_covered": bool(cell.get("not_covered", False)),
    }


def _apply_moop(member_paid: float, moop_remaining: float) -> (float, float):
    """
    Clamp member_paid to remaining MOOP.
    Returns (member_paid_clamped, new_moop_remaining)
    """
    if moop_remaining <= 0:
        return 0.0, 0.0
    paid = min(member_paid, moop_remaining)
    return paid, moop_remaining - paid


def calculate_service_costs(
    plan: Dict[str, Any],
    utilization: Dict[str, int],
    allowed_amounts: Dict[str, float],
    tier: str = "in_network",
    service_order: Optional[list] = None,
) -> Dict[str, Any]:
    """
    Returns:
      {
        "service_costs": {service_key: member_paid, ...},
        "by_service": {service_key: {...details...}},
        "deductible_applied": x,
        "moop_applied": y,
      }
    """
    deductible = _f(plan.get("deductible"), 0.0)
    moop, moop_used_fallback = _simulation_moop(plan.get("moop"))

    deductible_remaining = max(0.0, deductible)
    moop_remaining = max(0.0, moop)

    deductible_applied_total = 0.0
    moop_applied_total = 0.0

    service_costs: Dict[str, float] = {}
    by_service: Dict[str, Any] = {}

    keys = list(utilization.keys())
    ordered = service_order or DEFAULT_SERVICE_ORDER
    # deterministic ordering: known services first, then the rest
    keys_sorted = [k for k in ordered if k in utilization] + [
        k for k in keys if k not in ordered
    ]

    for service_key in keys_sorted:
        n = int(utilization.get(service_key, 0) or 0)
        if n <= 0:
            service_costs[service_key] = 0.0
            by_service[service_key] = {
                "events": 0,
                "allowed_total": 0.0,
                "member_paid": 0.0,
                "warnings": [],
            }
            continue

        allowed_per = _f(allowed_amounts.get(service_key), 0.0)
        allowed_total = max(0.0, allowed_per) * n

        cell_raw = _get_benefit_cell(plan, service_key, tier)
        cell = _coerce_cost_sharing(cell_raw)

        warnings = []
        if _benefit_data_unavailable(cell_raw):
            warnings.append(
                f"Benefit data unavailable for {service_key}/{tier}; "
                "estimate uses a conservative full-cost assumption."
            )

        # If not covered: member pays full allowed_total, but may or may not count toward MOOP (policy)
        if not cell["covered"]:
            member_paid = allowed_total
            counted = allowed_total if NOT_COVERED_COUNTS_TOWARD_MOOP else 0.0
            if not NOT_COVERED_COUNTS_TOWARD_MOOP and allowed_total > 0:
                warnings.append(
                    "Non-covered spending not counted toward MOOP (v1 policy)."
                )

            # Apply MOOP only if policy counts it
            if counted > 0:
                clamped, moop_remaining = _apply_moop(counted, moop_remaining)
                moop_applied_total += clamped
                if clamped < counted:
                    # member still pays full in our v1 model if non-covered counted? (rare policy)
                    # Keeping simple: if we ever enable counting, we clamp member_paid too.
                    member_paid = member_paid - (counted - clamped)

            service_costs[service_key] = member_paid
            by_service[service_key] = {
                "events": n,
                "allowed_total": allowed_total,
                "member_paid": member_paid,
                "deductible_applied": 0.0,
                "copay_applied": n * cell["copay"],
                "coinsurance_applied": 0.0,
                "warnings": warnings,
                "display": cell["display"],
            }
            continue

        # Covered path (aggregate approximation)
        remaining_allowed = allowed_total
        member_paid = 0.0

        # Deductible step (aggregate)
        ded_applied = 0.0
        if (
            cell["requires_deductible"]
            and deductible_remaining > 0
            and remaining_allowed > 0
        ):
            ded_applied = min(remaining_allowed, deductible_remaining)
            deductible_remaining -= ded_applied
            deductible_applied_total += ded_applied
            member_paid += ded_applied
            remaining_allowed -= ded_applied

        # Copay (aggregate)
        copay_applied = 0.0
        if cell["copay"] > 0 and n > 0:
            # Copay typically per visit/fill; cap to remaining allowed to avoid nonsense
            copay_total = n * cell["copay"]
            copay_applied = min(copay_total, remaining_allowed)
            member_paid += copay_applied
            remaining_allowed -= copay_applied

        # Coinsurance (aggregate)
        coins_applied = 0.0
        if cell["coinsurance"] > 0 and remaining_allowed > 0:
            coins_applied = remaining_allowed * cell["coinsurance"]
            member_paid += coins_applied
            remaining_allowed = 0.0

        # MOOP clamp (covered spending counts)
        clamped, moop_remaining = _apply_moop(member_paid, moop_remaining)
        moop_applied_total += clamped
        if clamped < member_paid:
            member_paid = clamped
            warnings.append(
                "Reached MOOP; additional covered spending capped in this scenario."
            )

        service_costs[service_key] = member_paid
        by_service[service_key] = {
            "events": n,
            "allowed_total": allowed_total,
            "member_paid": member_paid,
            "deductible_applied": ded_applied,
            "copay_applied": copay_applied,
            "coinsurance_applied": coins_applied,
            "requires_deductible": cell["requires_deductible"],
            "warnings": warnings,
            "display": cell["display"],
        }

    all_warnings = [MOOP_FALLBACK_WARNING] if moop_used_fallback else []
    for info in by_service.values():
        for warning in info.get("warnings", []):
            if warning not in all_warnings:
                all_warnings.append(warning)

    return {
        "service_costs": service_costs,
        "by_service": by_service,
        "deductible_applied": deductible_applied_total,
        "deductible_remaining": deductible_remaining,
        "moop_applied": moop_applied_total,
        "moop_remaining": moop_remaining,
        "moop_used_fallback": moop_used_fallback,
        "warnings": all_warnings,
    }


def calculate_annual_cost(
    plan: Dict[str, Any],
    utilization: Dict[str, int],
    allowed_amounts: Dict[str, float],
    tier: str = "in_network",
    premium_basis: str = "net",  # "net" | "gross"
    include_premiums: bool = True,
) -> Dict[str, Any]:
    premium_monthly = _f(
        plan.get(
            "premium_monthly_net" if premium_basis == "net" else "premium_monthly_gross"
        ),
        0.0,
    )
    annual_premium = premium_monthly * 12.0 if include_premiums else 0.0

    svc = calculate_service_costs(plan, utilization, allowed_amounts, tier=tier)
    medical_costs = sum(svc["service_costs"].values())
    total_cost = annual_premium + medical_costs

    # Soft sanity check: total medical costs should not exceed MOOP for covered spending,
    # but can exceed if user includes non-covered services (which we don't count to MOOP).
    # We'll compute a conservative upper bound.
    moop = _f(plan.get("moop"), 0.0)
    max_possible = (
        annual_premium + moop + medical_costs
    )  # too loose; avoid asserts in v1

    return {
        "annual_premium": round(annual_premium, 2),
        "medical_costs": round(medical_costs, 2),
        "total_cost": round(total_cost, 2),
        "service_costs": {k: round(v, 2) for k, v in svc["service_costs"].items()},
        "by_service": svc["by_service"],
        "warnings": svc["warnings"],
        "accumulator": {
            "deductible_applied": round(svc["deductible_applied"], 2),
            "deductible_remaining": round(svc["deductible_remaining"], 2),
            "moop_applied": round(svc["moop_applied"], 2),
            "moop_remaining": round(svc["moop_remaining"], 2),
            "moop_used_fallback": svc["moop_used_fallback"],
        },
    }
