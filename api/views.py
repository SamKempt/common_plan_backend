import uuid

from django.core.cache import cache
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from api.serializers import (
    StructuredPlansRequestSerializer,
    SimulateBatchRequestSerializer,
)

from engine.ingest.cms_client import FetchPlansParams, get_structured_plans
from engine.pricing.defaults import DEFAULT_ALLOWED_AMOUNTS
from engine.pricing.simulate import calculate_annual_cost
from engine.pricing.explain import explain_annual
from engine.benchmarking import apply_benchmarks


CACHE_TTL_SECONDS = 900  # 15 minutes


def _structured_cache_key(request_id: str) -> str:
    return f"commonplan:structured:{request_id}"


def _standardize_bundle(structured, zip_code: str, year: int) -> dict:
    """
    Ensure the cached object is the stable bundle shape.
    If engine already returns the full bundle, keep it untouched.
    """
    if (
        isinstance(structured, dict)
        and "market" in structured
        and "services" in structured
        and "plans" in structured
    ):
        return structured

    # Legacy fallback: if structured is list of plans, wrap it.
    if isinstance(structured, list):
        plans = structured
    elif isinstance(structured, dict) and "plans" in structured:
        plans = structured["plans"]
    else:
        plans = []

    # Minimal v1 services list (only used if engine didn't provide it)
    services = [
        {"key": "pcp", "label": "Primary care visits"},
        {"key": "specialist", "label": "Specialist visits"},
        {"key": "generic_rx", "label": "Generic Rx fills"},
        {"key": "er", "label": "ER visits"},
        {"key": "urgent_care", "label": "Urgent care visits"},
    ]

    return {
        "market": {"zip": zip_code, "year": year},
        "services": services,
        "plans": plans,
    }


class HealthView(APIView):
    def get(self, request):
        return Response({"ok": True}, status=status.HTTP_200_OK)


class StructuredPlansView(APIView):
    """
    POST /api/plans/structured
    Calls get_structured_plans(FetchPlansParams(...))
    Returns stable contract and caches the structured bundle keyed by request_id.
    """

    def post(self, request):
        ser = StructuredPlansRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        params = FetchPlansParams(
            zip_code=d["zip_code"],
            year=d["year"],
            income=d.get("income"),
            people=d.get("people"),  # can be None
            sort=d.get("sort", "premium"),
            order=d.get("order", "asc"),
            filters=d.get("filters"),
            offset=d.get("offset", 0),
        )

        structured = get_structured_plans(params)
        bundle = _standardize_bundle(structured, zip_code=d["zip_code"], year=d["year"])

        request_id = uuid.uuid4().hex
        cache.set(_structured_cache_key(request_id), bundle, timeout=CACHE_TTL_SECONDS)

        resp = {
            "request_id": request_id,
            "market": bundle["market"],
            "services": bundle["services"],
            "plans": bundle["plans"],
            "meta": {
                "plan_count": len(bundle.get("plans", [])),
                "cached_ttl_seconds": CACHE_TTL_SECONDS,
            },
        }
        return Response(resp, status=status.HTTP_200_OK)


class SimulateBatchView(APIView):
    """
    POST /api/plans/simulate_batch
    Reads cached bundle via request_id and simulates all plans under one scenario.
    """

    def post(self, request):
        ser = SimulateBatchRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        request_id = d["request_id"]
        bundle = cache.get(_structured_cache_key(request_id))

        if not bundle:
            return Response(
                {
                    "error": "request_id_expired",
                    "detail": "Run /api/plans/structured again.",
                },
                status=status.HTTP_410_GONE,
            )

        plans = bundle.get("plans", [])
        usage = d["usage"]
        tier = d.get("tier", "in_network")
        premium_basis = d.get("premium_basis", "net")
        include_premiums = d.get("include_premiums", True)
        include_details = d.get("include_details", False)

        allowed = dict(DEFAULT_ALLOWED_AMOUNTS)
        if d.get("allowed_amounts"):
            allowed.update(d["allowed_amounts"])

        results = []
        for plan in plans:
            r = calculate_annual_cost(
                plan=plan,
                utilization=usage,
                allowed_amounts=allowed,
                tier=tier,
                premium_basis=premium_basis,
                include_premiums=include_premiums,
            )

            row = {
                "plan_id": plan.get("plan_id"),
                "name": plan.get("name"),
                "issuer_name": plan.get("issuer_name"),
                "metal_level": plan.get("metal_level"),
                "type": plan.get("type"),
                "premium_monthly": plan.get(
                    "premium_monthly_net"
                    if premium_basis == "net"
                    else "premium_monthly_gross"
                ),
                "annual_premium": r.get("annual_premium"),
                "medical_costs": r.get("medical_costs"),
                "total_cost": r.get("total_cost"),
                "explain": explain_annual(r),
                "warnings": r.get("warnings", []),
            }

            if include_details:
                row["details"] = r

            results.append(row)

        apply_benchmarks(results, plans)
        results.sort(
            key=lambda x: (x.get("total_cost") is None, x.get("total_cost", 0))
        )

        return Response(
            {
                "request_id": request_id,
                "scenario": {
                    "usage": usage,
                    "allowed_amounts": allowed,
                    "tier": tier,
                    "premium_basis": premium_basis,
                    "include_premiums": include_premiums,
                    "include_details": include_details,
                },
                "results": results,
                "meta": {"count": len(results), "sorted_by": "total_cost"},
            },
            status=status.HTTP_200_OK,
        )
