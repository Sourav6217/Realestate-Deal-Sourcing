"""Core data structures: search criteria and the canonical listing schema."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any

STRATEGIES = {"fix_and_flip": "Fix & flip", "rental": "Rental", "ground_up": "Ground-up (land)"}
PROPERTY_TYPES = ["Single Family", "Townhouse", "Condo", "Multi-Family", "Land", "Manufactured", "Apartment"]

# canonical listing columns, in display order
LISTING_COLUMNS = [
    "listing_id", "source", "address", "city", "state", "zip", "county", "latitude", "longitude", "property_type",
    "beds", "baths", "sqft", "lot_sqft", "year_built", "price", "status", "listing_type", "days_on_market",
    "listed_date", "last_seen", "price_drops", "price_drop_pct", "hoa_fee", "mls_number", "agent_name", "agent_phone",
    "agent_email", "office_name", "url", "description", "retrieved_at",
]


@dataclass
class Criteria:
    strategy: str = "fix_and_flip"
    locations: list[dict] = field(default_factory=lambda: [{"city": "Baltimore", "state": "MD", "zip": ""}])
    max_price: float | None = None
    min_price: float | None = None
    min_beds: float | None = None
    min_baths: float | None = None
    min_sqft: float | None = None
    max_sqft: float | None = None
    property_types: list[str] = field(default_factory=list)
    min_year_built: int | None = None
    max_year_built: int | None = None
    min_dom: int | None = None
    max_dom: int | None = None
    prefer_distressed: bool = True
    keywords: list[str] = field(default_factory=list)
    status: str = "Active"
    exclude_hoa: bool = False
    text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Criteria":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def location_label(self) -> str:
        parts = []
        for loc in self.locations[:4]:
            parts.append(loc.get("zip") or f"{loc.get('city', '')}, {loc.get('state', '')}")
        more = len(self.locations) - 4
        return "; ".join(parts) + (f" (+{more} more)" if more > 0 else "")


def locations_to_text(locations: list[dict]) -> str:
    """One location per line: 'City, ST' or a ZIP code."""
    lines = []
    for loc in locations:
        if loc.get("zip"):
            lines.append(loc["zip"])
        elif loc.get("city"):
            lines.append(f"{loc['city']}, {loc.get('state', '')}".strip(", "))
    return "\n".join(lines)


def text_to_locations(text: str) -> list[dict]:
    import re
    out = []
    for line in re.split(r"[\n;]+", text or ""):
        line = line.strip()
        if not line:
            continue
        if re.fullmatch(r"\d{5}", line):
            out.append({"city": "", "state": "", "zip": line})
            continue
        parts = [p.strip() for p in line.split(",")]
        city = parts[0]
        state = parts[1].upper()[:2] if len(parts) > 1 else ""
        out.append({"city": city, "state": state, "zip": ""})
    return out
