from django.test import SimpleTestCase

from engine.ingest.normalize import normalize_plans
from engine.benchmarking import (
    affordability_scores,
    apply_benchmarks,
    coverage_assessment,
    coverage_score,
    overall_score,
)


def benefit(*, requires_deductible=False):
    return {
        "covered": True,
        "not_covered": False,
        "copay": 0.0,
        "coinsurance": 0.0,
        "requires_deductible": requires_deductible,
    }


def plan(*, deductible=3000, moop=7000, requires_deductible=False):
    return {
        "deductible": deductible,
        "moop": moop,
        "benefits": {
            key: {"in_network": benefit(requires_deductible=requires_deductible)}
            for key in ("pcp", "specialist", "generic_rx", "urgent_care", "er")
        },
    }


class BenchmarkingTests(SimpleTestCase):
    def test_affordability_normalizes_lower_cost_higher(self):
        self.assertEqual(affordability_scores([1000, 1500, 2000]), [100.0, 50.0, 0.0])
        self.assertEqual(affordability_scores([1000, 1000]), [70.0, 70.0])

    def test_overall_score_uses_expected_weights(self):
        self.assertEqual(overall_score(100, 80, 70, 90), 88.5)

    def test_missing_fields_use_conservative_assumptions(self):
        self.assertLess(coverage_score({}), 70.0)
        self.assertLess(coverage_score({"moop": 0}), 70.0)
        results = [{"plan_id": "unknown", "total_cost": 1000}]
        apply_benchmarks(results, [{}])
        self.assertLess(results[0]["coverage_score"], 70.0)
        self.assertEqual(results[0]["quality_score"], 70.0)
        self.assertEqual(results[0]["access_score"], 70.0)

    def test_normalization_distinguishes_missing_and_zero_deductible(self):
        normalized = normalize_plans(
            {
                "plans": [
                    {"id": "missing"},
                    {"id": "zero", "deductibles": [{"amount": 0}]},
                    {"id": "positive", "deductibles": [{"amount": 3000}]},
                ]
            }
        )
        by_id = {item["plan_id"]: item for item in normalized["plans"]}

        self.assertEqual(by_id["missing"]["deductible"], 0.0)
        self.assertFalse(by_id["missing"]["deductible_available"])
        self.assertEqual(by_id["zero"]["deductible"], 0.0)
        self.assertTrue(by_id["zero"]["deductible_available"])
        self.assertEqual(by_id["positive"]["deductible"], 3000.0)
        self.assertTrue(by_id["positive"]["deductible_available"])

    def test_valid_zero_deductible_scores_better_than_missing_deductible(self):
        zero = plan(deductible=0)
        missing = {**plan(deductible=0), "deductible_available": False}

        self.assertGreater(coverage_score(zero), coverage_score(missing))
        self.assertFalse(coverage_assessment(zero)["warnings"])
        self.assertIn(
            "Deductible unavailable",
            coverage_assessment(missing)["warnings"][0],
        )

    def test_positive_deductible_scores_normally(self):
        zero = plan(deductible=0)
        positive = plan(deductible=3000)
        high = plan(deductible=9000)

        self.assertGreater(coverage_score(zero), coverage_score(positive))
        self.assertGreater(coverage_score(positive), coverage_score(high))

    def test_removing_moop_does_not_improve_coverage_score(self):
        complete = plan(deductible=9200, moop=9200, requires_deductible=True)
        missing_moop = plan(deductible=9200, moop=None, requires_deductible=True)

        self.assertLess(coverage_score(missing_moop), coverage_score(complete))

    def test_catastrophic_limits_score_worse_than_lower_limits(self):
        catastrophic = plan(deductible=9200, moop=9200, requires_deductible=True)
        lower_limits = plan(deductible=3000, moop=7000, requires_deductible=True)

        self.assertLess(coverage_score(catastrophic), coverage_score(lower_limits))

    def test_deductible_gated_no_charge_scores_worse_than_true_no_charge(self):
        gated = plan(requires_deductible=True)
        first_dollar = plan(requires_deductible=False)

        self.assertLess(coverage_score(gated), coverage_score(first_dollar))

    def test_missing_limits_emit_benchmark_warning(self):
        assessment = coverage_assessment(plan(deductible=None, moop=None))
        results = [{"plan_id": "missing", "total_cost": 1000}]
        apply_benchmarks(results, [{"plan_id": "missing", **plan(deductible=None, moop=None)}])

        self.assertEqual(len(assessment["warnings"]), 2)
        self.assertEqual(results[0]["benchmark_warnings"], assessment["warnings"])
        self.assertIn(assessment["warnings"][0], results[0]["benchmark_reasons"])

    def test_assigns_primary_labels_and_reasons(self):
        plans = [
            {"plan_id": "cheap", "deductible": 9000, "moop": 9000, "type": "HMO"},
            {"plan_id": "coverage", "deductible": 0, "moop": 1000, "type": "PPO"},
            {"plan_id": "middle", "deductible": 5000, "moop": 7000, "type": "EPO"},
        ]
        results = [
            {"plan_id": "cheap", "total_cost": 1000},
            {"plan_id": "coverage", "total_cost": 3000},
            {"plan_id": "middle", "total_cost": 2000},
        ]

        apply_benchmarks(results, plans)

        by_id = {row["plan_id"]: row for row in results}
        self.assertEqual(by_id["cheap"]["benchmark_label"], "Best Overall")
        self.assertEqual(by_id["coverage"]["benchmark_label"], "Best Coverage")
        self.assertTrue(by_id["cheap"]["benchmark_reasons"])
