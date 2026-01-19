from django.conf import settings
from django.test import TestCase

import os

from engine.ingest.cms_client import (
    FetchPlansParams,
    fetch_plans_raw,
    get_structured_plans,
)

from django.conf import settings

ACA_API_KEY = settings.ACA_API_KEY


class MarketplaceAPISmokeTest(TestCase):
    """
    Live smoke test against marketplace.api.healthcare.gov.

    This is NOT a unit test; it calls a real upstream service.
    Run locally when wiring ingestion.
    """

    @staticmethod
    def _skip_if_no_key(testcase: "MarketplaceAPISmokeTest") -> None:
        if not ACA_API_KEY:
            testcase.skipTest(
                "ACA_API_KEY not set; skipping live marketplace API smoke test."
            )

    def test_fetch_plans_raw_returns_expected_shape(self):
        self._skip_if_no_key(self)

        params = FetchPlansParams(
            zip_code="53202",
            year=2025,
            income=55000,
            people=[
                {
                    "age": 27,
                    "is_pregnant": False,
                    "is_parent": False,
                    "uses_tobacco": False,
                    "gender": "Male",
                }
            ],
            sort="premium",
            order="asc",
            filters=None,
            offset=0,
        )

        raw = fetch_plans_raw(params)

        # Basic sanity checks (shape varies; keep it forgiving)
        self.assertIsInstance(raw, dict)
        self.assertIn("plans", raw, "Expected 'plans' key in marketplace response")
        self.assertIsInstance(raw["plans"], list)
        self.assertGreater(len(raw["plans"]), 0, "Expected at least 1 plan in response")

        first_plan = raw["plans"][0]
        self.assertIsInstance(first_plan, dict)
        self.assertIn("id", first_plan)

    def test_get_plans_structured_returns_structured_list(self):
        self._skip_if_no_key(self)

        params = FetchPlansParams(
            zip_code="53202",
            year=2025,
            income=55000,
            people=[
                {
                    "age": 27,
                    "is_pregnant": False,
                    "is_parent": False,
                    "uses_tobacco": False,
                    "gender": "Male",
                }
            ],
            sort="premium",
            order="asc",
            filters=None,
            offset=0,
        )

        structured = get_structured_plans(params)

        # Assumes normalize.normalize_plans returns List[Dict]
        self.assertIsInstance(structured, list)
        self.assertGreater(len(structured), 0, "Expected at least 1 structured plan")

        first = structured[0]
        # Match your current normalization keys (from structure_mutli_plans)
        self.assertIn("Plan_ID", first)
        self.assertIn("Monthly_Premium", first)
        self.assertIn("Deductible_Amount", first)
        self.assertIn("MOOP", first)
