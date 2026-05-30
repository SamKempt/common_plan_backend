from django.test import SimpleTestCase

from api.serializers import SimulateBatchRequestSerializer
from engine.ingest.normalize import normalize_plans
from engine.pricing.simulate import (
    MOOP_FALLBACK_WARNING,
    SIMULATION_MOOP_FALLBACK,
    calculate_annual_cost,
)


SERVICES = ("pcp", "specialist", "generic_rx", "urgent_care", "er")
ALLOWED = {
    "pcp": 150.0,
    "specialist": 250.0,
    "generic_rx": 15.0,
    "urgent_care": 200.0,
    "er": 1200.0,
}


def benefit(
    *, copay=0.0, coinsurance=0.0, requires_deductible=False, covered=True
):
    return {
        "covered": covered,
        "not_covered": not covered,
        "copay": copay,
        "coinsurance": coinsurance,
        "requires_deductible": requires_deductible,
        "display": "Synthetic benefit",
    }


def plan(*, moop=10000.0, deductible=0.0, benefits=None):
    return {
        "premium_monthly_net": 0.0,
        "premium_monthly_gross": 0.0,
        "deductible": deductible,
        "moop": moop,
        "benefits": benefits
        if benefits is not None
        else {
            service: {"in_network": benefit(), "out_of_network": benefit()}
            for service in SERVICES
        },
    }


def usage(**overrides):
    values = {service: 0 for service in SERVICES}
    values.update(overrides)
    return values


class SimulatorSemanticsTests(SimpleTestCase):
    def test_missing_moop_does_not_make_covered_care_free(self):
        p = plan(moop=None)
        p["benefits"]["pcp"]["in_network"] = benefit(copay=25.0)

        result = calculate_annual_cost(p, usage(pcp=2), ALLOWED)

        self.assertEqual(result["medical_costs"], 50.0)
        self.assertEqual(result["total_cost"], 50.0)
        self.assertTrue(result["accumulator"]["moop_used_fallback"])
        self.assertEqual(
            result["accumulator"]["moop_remaining"],
            SIMULATION_MOOP_FALLBACK - 50.0,
        )
        self.assertIn(MOOP_FALLBACK_WARNING, result["warnings"])

    def test_missing_moop_is_not_presented_as_real_plan_data(self):
        normalized = normalize_plans({"plans": [{"id": "missing-moop"}]})

        self.assertIsNone(normalized["plans"][0]["moop"])
        self.assertNotEqual(normalized["plans"][0]["moop"], SIMULATION_MOOP_FALLBACK)

    def test_invalid_moop_values_use_high_cap_fallback(self):
        for invalid_moop in (0, -1, "invalid"):
            with self.subTest(moop=invalid_moop):
                p = plan(moop=invalid_moop)
                p["benefits"]["pcp"]["in_network"] = benefit(copay=25.0)

                result = calculate_annual_cost(p, usage(pcp=2), ALLOWED)

                self.assertEqual(result["medical_costs"], 50.0)
                self.assertTrue(result["accumulator"]["moop_used_fallback"])

    def test_pcp_copay_usage_increases_total_cost(self):
        self._assert_copay_total("pcp", 25.0, 2, 50.0)

    def test_specialist_copay_usage_increases_total_cost(self):
        self._assert_copay_total("specialist", 40.0, 3, 120.0)

    def test_generic_rx_usage_increases_total_cost(self):
        self._assert_copay_total("generic_rx", 10.0, 4, 40.0)

    def test_urgent_care_usage_increases_total_cost(self):
        self._assert_copay_total("urgent_care", 75.0, 2, 150.0)

    def test_er_deductible_and_coinsurance_follow_current_policy(self):
        p = plan(deductible=500.0)
        p["benefits"]["er"]["in_network"] = benefit(
            coinsurance=0.2, requires_deductible=True
        )

        result = calculate_annual_cost(p, usage(er=1), ALLOWED)

        self.assertEqual(result["medical_costs"], 640.0)
        self.assertEqual(result["by_service"]["er"]["deductible_applied"], 500.0)
        self.assertEqual(result["by_service"]["er"]["coinsurance_applied"], 140.0)

    def test_valid_moop_caps_covered_member_spending(self):
        p = plan(moop=100.0)
        p["benefits"]["er"]["in_network"] = benefit(
            coinsurance=1.0, requires_deductible=False
        )

        result = calculate_annual_cost(p, usage(er=1), ALLOWED)

        self.assertEqual(result["medical_costs"], 100.0)
        self.assertEqual(result["accumulator"]["moop_remaining"], 0.0)
        self.assertFalse(result["accumulator"]["moop_used_fallback"])

    def test_unknown_benefit_data_adds_conservative_warning(self):
        p = plan(benefits={})

        result = calculate_annual_cost(p, usage(pcp=1), ALLOWED)

        self.assertEqual(result["medical_costs"], 150.0)
        self.assertIn(
            "estimate uses a conservative full-cost assumption",
            result["by_service"]["pcp"]["warnings"][0],
        )
        self.assertIn(
            "estimate uses a conservative full-cost assumption",
            result["warnings"][0],
        )

    def _assert_copay_total(self, service, copay, events, expected):
        p = plan()
        p["benefits"][service]["in_network"] = benefit(copay=copay)

        result = calculate_annual_cost(p, usage(**{service: events}), ALLOWED)

        self.assertEqual(result["medical_costs"], expected)
        self.assertEqual(result["total_cost"], expected)


class SimulateBatchSerializerTests(SimpleTestCase):
    def test_unknown_usage_service_key_is_rejected(self):
        serializer = SimulateBatchRequestSerializer(
            data={"request_id": "request", "usage": {"typo_service": 1}}
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("Unknown service key(s): typo_service", str(serializer.errors))

    def test_unknown_allowed_amount_service_key_is_rejected(self):
        serializer = SimulateBatchRequestSerializer(
            data={
                "request_id": "request",
                "usage": {"pcp": 1},
                "allowed_amounts": {"typo_service": 100},
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("Unknown service key(s): typo_service", str(serializer.errors))
