# engine/ingest/aca_utils.py

from typing import Tuple
import requests
from django.conf import settings


class ACAUtilsError(RuntimeError):
    """Raised when ACA utility endpoints fail."""


BASE_URL = "https://marketplace.api.healthcare.gov"


def get_fips_code(zip_code: str) -> Tuple[str, str, str]:
    """
    Given a 5-digit ZIP code, return:
      (county_fips, zip_code, state)

    Raises ACAUtilsError on failure.
    """
    if not getattr(settings, "ACA_API_KEY", ""):
        raise ACAUtilsError("ACA_API_KEY is not configured")

    url = f"{BASE_URL}/api/v1/counties/by/zip/{zip_code}"

    headers = {
        "accept": "application/json",
        "apikey": settings.ACA_API_KEY,
    }

    try:
        resp = requests.get(url, headers=headers, timeout=10)
    except requests.RequestException as e:
        raise ACAUtilsError(f"FIPS lookup failed: {e}") from e

    if resp.status_code != 200:
        raise ACAUtilsError(
            f"FIPS lookup failed status={resp.status_code} body={resp.text[:500]}"
        )

    try:
        data = resp.json()
    except ValueError as e:
        raise ACAUtilsError(f"FIPS lookup returned non-JSON body") from e

    try:
        county = data["counties"][0]
        fips_code = county["fips"]
        state = county["state"]
    except (KeyError, IndexError) as e:
        raise ACAUtilsError(f"Unexpected FIPS response shape: {data}") from e

    return fips_code, zip_code, state
