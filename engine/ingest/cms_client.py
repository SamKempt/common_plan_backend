# engine/ingest/cms_client.py
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests
from requests import Response

from engine.ingest import normalize
from engine.ingest import aca_utils

from django.conf import settings

ACA_API_KEY = settings.ACA_API_KEY


ZIP_RE = re.compile(r"^\d{5}$")

BASE_URL = "https://marketplace.api.healthcare.gov"
SEARCH_PATH = "/api/v1/plans/search"


@dataclass(frozen=True)
class FetchPlansParams:
    zip_code: str
    year: int
    income: int
    people: Optional[List[Dict[str, Any]]]
    sort: Optional[str] = "premium"
    order: str = "asc"
    filters: Optional[Dict[str, Any]] = None
    offset: int = 0


class UpstreamError(RuntimeError):
    """Upstream API failed (Bad Gateway)."""


def _validate_zip(zip_code: str) -> None:
    if not ZIP_RE.match(zip_code):
        raise ValueError("Invalid ZIP code")


def _default_people() -> List[Dict[str, Any]]:
    return [
        {
            "age": 40,
            "is_pregnant": False,
            "is_parent": False,
            "uses_tobacco": False,
            "gender": "Male",
        }
    ]


def _raise_for_upstream(resp: Response) -> None:
    """
    Convert non-2xx responses into a helpful exception with a body preview.
    """
    if 200 <= resp.status_code < 300:
        return

    text_preview = (resp.text or "")[:800]
    raise UpstreamError(
        f"Marketplace API error status={resp.status_code} url={resp.url} body={text_preview}"
    )


def fetch_plans_raw(params: FetchPlansParams) -> Dict[str, Any]:
    """
    Calls marketplace.api.healthcare.gov and returns RAW JSON dict response.
    No normalization / structuring happens here.
    """
    _validate_zip(params.zip_code)

    if not ACA_API_KEY:
        raise UpstreamError("ACA_API_KEY is not set in environment")

    fips_code, zip_code, state = aca_utils.get_fips_code(params.zip_code)
    people = (
        params.people
        if isinstance(params.people, list) and params.people
        else _default_people()
    )

    payload: Dict[str, Any] = {
        "household": {
            "income": int(params.income),
            "people": people,
            "has_married_couple": False,
        },
        "offset": int(params.offset),
        "order": params.order,
        "place": {"countyfips": fips_code, "state": state, "zipcode": zip_code},
        "sort": params.sort or "premium",
        "year": int(params.year),
        "market": "Individual",
    }

    if params.filters:
        payload["filter"] = {"metal_levels": params.filters}

    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "apikey": ACA_API_KEY,
    }

    # Requests best practices:
    # - Set a timeout so you don't hang forever
    # - Use json=payload to avoid manual json.dumps
    url = f"{BASE_URL}{SEARCH_PATH}"
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=20)
    except requests.RequestException as e:
        raise UpstreamError(
            f"Marketplace API request failed: {e.__class__.__name__}: {e}"
        ) from e

    _raise_for_upstream(resp)

    # Parse JSON with good error message if upstream returns non-JSON
    try:
        return resp.json()
    except ValueError as e:
        text_preview = (resp.text or "")[:800]
        raise UpstreamError(
            f"Marketplace API returned non-JSON body: {text_preview}"
        ) from e


def get_structured_plans(params: FetchPlansParams) -> List[Dict[str, Any]]:
    """
    Returns STRUCTURED plan objects (app-friendly schema).
    """
    raw = fetch_plans_raw(params)
    structured = normalize.normalize_plans(
        raw, zip_code=params.zip_code, year=params.year
    )

    # If normalize returns {"plans": [...]}, uncomment:
    # structured = structured["plans"]

    return structured
