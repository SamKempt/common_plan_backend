# engine/ingest/normalize.py
from __future__ import annotations

from typing import Any, Dict, List, Optional


SERVICE_MAP: Dict[str, Dict[str, str]] = {
    "pcp": {
        "label": "Primary care visits",
        "benefit_type": "PRIMARY_CARE_VISIT_TO_TREAT_AN_INJURY_OR_ILLNESS",
    },
    "specialist": {"label": "Specialist visits", "benefit_type": "SPECIALIST_VISIT"},
    "generic_rx": {"label": "Generic prescriptions", "benefit_type": "GENERIC_DRUGS"},
    "er": {"label": "ER visits", "benefit_type": "EMERGENCY_ROOM_SERVICES"},
    "urgent_care": {
        "label": "Urgent care visits",
        "benefit_type": "URGENT_CARE_CENTERS_OR_FACILITIES",
    },
}

IN_NETWORK_TIER = "In-Network"
OUT_NETWORK_TIER = "Out-of-Network"


# ----------------------------
# Tiny parsing utilities
# ----------------------------


def _s(x: Any) -> str:
    return (x or "").strip()


def _sl(x: Any) -> str:
    return _s(x).lower()


def _to_float_or_none(x: Any) -> Optional[float]:
    if x is None:
        return None
    try:
        if isinstance(x, str) and not x.strip():
            return None
        return float(x)
    except (TypeError, ValueError):
        return None


def _contains_no_charge(text: str) -> bool:
    t = _sl(text)
    return ("no charge" in t) or ("$0" in t) or ("zero" in t)


def _is_not_covered(display: str) -> bool:
    return "not covered" in _sl(display)


def _normalize_coinsurance_rate(raw_rate: Optional[float]) -> Optional[float]:
    """Return coinsurance as a 0..1 fraction. If rate > 1, treat as percent."""
    if raw_rate is None:
        return None
    return raw_rate / 100.0 if raw_rate > 1.0 else raw_rate


def _requires_deductible(cs: Dict[str, Any], display: str) -> bool:
    """
    Conservative policy:
      - BBD => False
      - Not BBD => True
      - Unknown/missing/NA => True
    """
    bbd = _sl(cs.get("benefit_before_deductible"))

    if bbd:
        if "not applicable" in bbd or bbd in {"n/a", "na"}:
            return True
        if "bbd" in bbd:
            return "not" in bbd  # "not bbd" => True, "bbd" => False

    txt = " ".join(
        [_sl(display), _sl(cs.get("coinsurance_options")), _sl(cs.get("copay_options"))]
    )
    if "before deductible" in txt:
        return False
    if "after deductible" in txt:
        return True

    return True


# ----------------------------
# Normalized tier constructors
# ----------------------------


def _tier_unknown() -> Dict[str, Any]:
    return {
        "covered": None,
        "not_covered": False,
        "copay": None,
        "coinsurance": None,
        "requires_deductible": True,  # conservative default
        "display": "Unknown",
    }


def _tier_not_covered(display: str) -> Dict[str, Any]:
    return {
        "covered": False,
        "not_covered": True,
        "copay": None,
        "coinsurance": None,
        "requires_deductible": True,
        "display": display or "Not Covered",
    }


def _tier_covered(
    *,
    display: str,
    copay: Optional[float],
    coinsurance: Optional[float],
    requires_deductible: bool,
) -> Dict[str, Any]:
    return {
        "covered": True,
        "not_covered": False,
        "copay": copay,
        "coinsurance": coinsurance,
        "requires_deductible": requires_deductible,
        "display": display or "Covered",
    }


# ----------------------------
# Cost-sharing normalization
# ----------------------------


def _normalize_cost_sharing(cs: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Convert one CMS cost_sharing row into stable shape.
    Output contract unchanged:
      { covered, not_covered, copay, coinsurance, requires_deductible, display }
    """
    if not cs:
        return _tier_unknown()

    display = _s(cs.get("display_string"))
    if _is_not_covered(display):
        return _tier_not_covered(display)

    req_ded = _requires_deductible(cs, display)

    raw_copay = _to_float_or_none(cs.get("copay_amount"))
    raw_coins = _to_float_or_none(cs.get("coinsurance_rate"))
    coins = _normalize_coinsurance_rate(raw_coins)

    # Copay rules:
    # - If missing => None
    # - If 0:
    #     - keep 0 if display suggests $0/no charge
    #     - else, if coins exists => None (avoid "$0 copay" misread)
    #     - else keep 0 (rare but acceptable)
    copay: Optional[float] = None
    if raw_copay is not None:
        if raw_copay == 0:
            if _contains_no_charge(display):
                copay = 0.0
            else:
                copay = 0.0 if coins is None else None
        else:
            copay = raw_copay

    return _tier_covered(
        display=display, copay=copay, coinsurance=coins, requires_deductible=req_ded
    )


def _pick_cost_sharing_by_tier(
    cost_sharings: List[Dict[str, Any]], tier_name: str
) -> Optional[Dict[str, Any]]:
    for cs in cost_sharings or []:
        if _s(cs.get("network_tier")) == tier_name:
            return cs
    return None


# ----------------------------
# Benefit normalization
# ----------------------------


def _index_benefits_by_type(plan: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for b in plan.get("benefits") or []:
        btype = b.get("type")
        if isinstance(btype, str) and btype:
            out[btype] = b
    return out


def _normalize_benefit_for_service(
    benefits_by_type: Dict[str, Dict[str, Any]], benefit_type: str
) -> Dict[str, Any]:
    b = benefits_by_type.get(benefit_type)
    if not b:
        return {"in_network": _tier_unknown(), "out_of_network": _tier_unknown()}

    cs_list = b.get("cost_sharings") or []
    in_cs = _pick_cost_sharing_by_tier(cs_list, IN_NETWORK_TIER)
    out_cs = _pick_cost_sharing_by_tier(cs_list, OUT_NETWORK_TIER)

    return {
        "in_network": _normalize_cost_sharing(in_cs),
        "out_of_network": _normalize_cost_sharing(out_cs),
    }


def _get_amount_first(items: Any) -> Optional[float]:
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        return None
    return _to_float_or_none(items[0].get("amount"))


# ----------------------------
# Public API
# ----------------------------


def normalize_plans(
    raw: Dict[str, Any], zip_code: Optional[str] = None, year: Optional[int] = None
) -> Dict[str, Any]:
    plans_in = raw.get("plans") or []

    services = [{"key": k, "label": v["label"]} for k, v in SERVICE_MAP.items()]
    out_plans: List[Dict[str, Any]] = []

    for plan in plans_in:
        issuer = plan.get("issuer") or {}

        premium_gross = float(_to_float_or_none(plan.get("premium")) or 0.0)
        premium_net = _to_float_or_none(plan.get("premium_w_credit"))
        if premium_net is None:
            premium_net = premium_gross

        deductible = _get_amount_first(plan.get("deductibles"))
        moop = _get_amount_first(plan.get("moops"))

        benefits_by_type = _index_benefits_by_type(plan)
        benefits_out = {
            service_key: _normalize_benefit_for_service(
                benefits_by_type, meta["benefit_type"]
            )
            for service_key, meta in SERVICE_MAP.items()
        }

        out_plans.append(
            {
                "plan_id": plan.get("id"),
                "name": plan.get("name"),
                "issuer_name": issuer.get("name"),
                "issuer_url": issuer.get("shop_url") or issuer.get("individual_url"),
                "metal_level": plan.get("metal_level"),
                "type": plan.get("type"),
                "state": plan.get("state"),
                "premium_monthly_gross": premium_gross,
                "premium_monthly_net": premium_net,
                "deductible": deductible if deductible is not None else 0.0,
                "deductible_available": deductible is not None,
                # Preserve unavailable MOOP data. The simulator applies a private
                # high-cap fallback so missing limits never make covered care free.
                "moop": moop,
                "flags": {
                    "has_national_network": bool(
                        plan.get("has_national_network", False)
                    ),
                    "hsa_eligible": bool(plan.get("hsa_eligible", False)),
                    "specialist_referral_required": bool(
                        plan.get("specialist_referral_required", False)
                    ),
                    "is_standardized_plan": bool(
                        plan.get("is_standardized_plan", False)
                    ),
                },
                "links": {
                    "benefits_url": plan.get("benefits_url"),
                    "brochure_url": plan.get("brochure_url"),
                    "formulary_url": plan.get("formulary_url"),
                    "network_url": plan.get("network_url"),
                },
                "benefits": benefits_out,
            }
        )

    return {
        "market": {"zip": zip_code, "year": year},
        "services": services,
        "plans": out_plans,
    }
