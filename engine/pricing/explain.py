from typing import Any, Dict, List


def explain_annual(result: Dict[str, Any]) -> List[str]:
    bullets: List[str] = []

    premium = float(result.get("annual_premium", 0.0))
    medical = float(result.get("medical_costs", 0.0))
    total = float(result.get("total_cost", 0.0))

    if total > 0:
        oop_share = medical / total
        if oop_share > 0.6:
            bullets.append(
                "Most of your cost comes from medical usage rather than premiums in this scenario."
            )
        elif oop_share < 0.3:
            bullets.append(
                "Most of your cost comes from premiums rather than medical usage in this scenario."
            )

    by_service = result.get("by_service") or {}
    top = None
    top_paid = 0.0
    for k, info in by_service.items():
        paid = float((info or {}).get("member_paid", 0.0))
        if paid > top_paid:
            top_paid = paid
            top = k
    if top and top_paid > 0:
        bullets.append(f"The biggest spend driver is **{top}**.")

    acc = result.get("accumulator") or {}
    if float(acc.get("deductible_applied", 0.0)) > 0:
        bullets.append(
            "You pay into the deductible under this scenario (front-loaded costs)."
        )
    if float(acc.get("moop_remaining", 1.0)) <= 0:
        bullets.append(
            "You hit the MOOP in this scenario; additional covered spending is capped."
        )

    # surface warnings if present
    warn_count = 0
    for k, info in by_service.items():
        warn_count += len((info or {}).get("warnings") or [])
    if warn_count:
        bullets.append(
            "Some benefits were priced conservatively due to missing/ambiguous coverage signals."
        )

    return bullets
