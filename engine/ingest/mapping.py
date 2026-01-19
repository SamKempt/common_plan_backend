# engine/ingest/mapping.py
from __future__ import annotations

from typing import Dict, List, TypedDict


class ServiceDef(TypedDict):
    key: str
    label: str
    raw_benefit_types: List[str]


# Core services for v1 (wireframe-aligned)
SERVICES: List[ServiceDef] = [
    {
        "key": "pcp",
        "label": "Primary care visits",
        "raw_benefit_types": ["PRIMARY_CARE_VISIT_TO_TREAT_AN_INJURY_OR_ILLNESS"],
    },
    {
        "key": "specialist",
        "label": "Specialist visits",
        "raw_benefit_types": ["SPECIALIST_VISIT"],
    },
    {
        "key": "generic_rx",
        "label": "Generic prescriptions",
        "raw_benefit_types": ["GENERIC_DRUGS"],
    },
    {
        "key": "er",
        "label": "ER visits",
        "raw_benefit_types": ["EMERGENCY_ROOM_SERVICES"],
    },
    {
        "key": "urgent_care",
        "label": "Urgent care visits",
        "raw_benefit_types": ["URGENT_CARE_CENTERS_OR_FACILITIES"],
    },
]

# Build fast lookup: raw benefit type -> service key
BENEFIT_TYPE_TO_SERVICE: Dict[str, str] = {}
for svc in SERVICES:
    for raw_type in svc["raw_benefit_types"]:
        BENEFIT_TYPE_TO_SERVICE[raw_type] = svc["key"]


# We normalize tiers into these keys (you can add tier2 later if needed)
NETWORK_TIER_KEY_MAP = {
    "In-Network": "in_network",
    "Out-of-Network": "out_of_network",
    "In-Network Tier 2": "in_network_tier2",
}

# Which tiers we care about in v1
NORMALIZED_TIER_KEYS = ["in_network", "out_of_network"]  # optionally add "in_network_tier2"

# Basic default scenario (so UI can render instantly if you choose to include it)
DEFAULT_SCENARIO = {
    "pcp": 2,
    "specialist": 4,
    "generic_rx": 6,
    "er": 1,
    "urgent_care": 0,
}



DEFAULT_TIER = {
    "covered": False,
    "not_covered": True,
    "copay": None,
    "coinsurance": None,
    "requires_deductible": None,
    "display": "Not Available",
}

