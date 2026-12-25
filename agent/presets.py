"""Summit Dev buy-box presets (from the portfolio memo) and a small city gazetteer."""
from __future__ import annotations

from .models import Criteria


def _locs(state: str, *cities: str) -> list[dict]:
    return [{"city": c, "state": state, "zip": ""} for c in cities]


PRESETS: dict[str, Criteria] = {
    "Baltimore flips (≤ $250K)": Criteria(
        strategy="fix_and_flip", locations=_locs("MD", "Baltimore"), max_price=250000, min_beds=2, min_baths=1,
        property_types=["Townhouse", "Single Family"], prefer_distressed=True,
        text="Find fix-and-flip row homes in Baltimore, Maryland under $250,000 with at least 2 bedrooms."),
    "Long Island flips (≤ $600K)": Criteria(
        strategy="fix_and_flip", max_price=600000, min_beds=3, min_baths=1, property_types=["Single Family"],
        locations=_locs("NY", "Brentwood", "Central Islip", "Bay Shore", "Patchogue", "Medford", "Coram", "Centereach",
                        "Shirley", "Mastic", "Rocky Point", "Huntington Station", "West Babylon", "Hempstead", "Freeport", "Baldwin", "Wyandanch"),
        text="Find fix-and-flip single-family homes on Long Island under $600,000 with 3+ bedrooms."),
    "Houston flips (≤ $125K)": Criteria(
        strategy="fix_and_flip", max_price=125000, min_beds=3, min_baths=1, property_types=["Single Family"],
        locations=_locs("TX", "Houston", "Pasadena", "La Marque", "Baytown", "Galena Park"),
        text="Find fix-and-flip single-family houses in Houston, Texas under $125,000 with 3+ bedrooms."),
    "Bay Area rentals ($700K–$750K)": Criteria(
        strategy="rental", min_price=700000, max_price=750000, min_beds=3, min_baths=2, property_types=["Single Family"],
        locations=_locs("CA", "Oakland", "Hayward", "Richmond", "San Leandro", "Vallejo", "Antioch", "Concord"), prefer_distressed=False,
        text="Find single-family rental properties in the Bay Area between $700,000 and $750,000."),
    "Bay Area ground-up lots (≤ $200K)": Criteria(
        strategy="ground_up", max_price=200000, property_types=["Land"], prefer_distressed=False,
        locations=_locs("CA", "Vallejo", "Antioch", "Oakland", "Fairfield", "Richmond"),
        text="Find residential land lots in the Bay Area under $200,000 for ground-up development."),
}

# (lat, lon) centres, used for demo data and as a map fallback
CITY_CENTERS: dict[tuple[str, str], tuple[float, float]] = {
    ("baltimore", "MD"): (39.2904, -76.6122), ("houston", "TX"): (29.7604, -95.3698), ("pasadena", "TX"): (29.6911, -95.2091),
    ("la marque", "TX"): (29.3686, -94.9710), ("baytown", "TX"): (29.7355, -94.9774), ("galena park", "TX"): (29.7339, -95.2327),
    ("oakland", "CA"): (37.8044, -122.2712), ("hayward", "CA"): (37.6688, -122.0808), ("richmond", "CA"): (37.9358, -122.3477),
    ("san leandro", "CA"): (37.7249, -122.1561), ("vallejo", "CA"): (38.1041, -122.2566), ("antioch", "CA"): (38.0049, -121.8058),
    ("concord", "CA"): (37.9780, -122.0311), ("fairfield", "CA"): (38.2494, -122.0400),
    ("brentwood", "NY"): (40.7812, -73.2462), ("central islip", "NY"): (40.7907, -73.2012), ("bay shore", "NY"): (40.7251, -73.2454),
    ("patchogue", "NY"): (40.7656, -73.0151), ("medford", "NY"): (40.8176, -73.0001), ("coram", "NY"): (40.8687, -73.0015),
    ("centereach", "NY"): (40.8587, -73.0807), ("shirley", "NY"): (40.7951, -72.8668), ("mastic", "NY"): (40.8068, -72.8581),
    ("rocky point", "NY"): (40.9528, -72.9390), ("huntington station", "NY"): (40.8531, -73.4119), ("west babylon", "NY"): (40.7176, -73.3544),
    ("hempstead", "NY"): (40.7062, -73.6187), ("freeport", "NY"): (40.6576, -73.5832), ("baldwin", "NY"): (40.6565, -73.6091),
    ("wyandanch", "NY"): (40.7498, -73.3779),
}

# location keywords understood by the request parser
REGION_ALIASES: dict[str, tuple[str, list[dict]]] = {
    "long island": ("NY", PRESETS["Long Island flips (≤ $600K)"].locations),
    "bay area": ("CA", PRESETS["Bay Area rentals ($700K–$750K)"].locations),
}
