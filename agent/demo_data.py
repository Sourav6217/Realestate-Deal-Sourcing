"""Synthetic listings so the app can be demonstrated without an API key.  NOT real properties."""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

from .models import Criteria
from .normalize import finalize
from .presets import CITY_CENTERS

ZIPS = {
    ("baltimore", "MD"): ["21224", "21231", "21213", "21217", "21218", "21223", "21205", "21229", "21215", "21206"],
    ("houston", "TX"): ["77033", "77016", "77020", "77091", "77026", "77051", "77088"],
}
STREETS = ["Maple", "Oak", "Pine", "Cedar", "Elm", "Birch", "Walnut", "Lincoln", "Madison", "Jefferson", "Highland", "Park", "Lake", "Hill", "Church", "Main", "Water", "Mill"]
SUFFIXES = ["St", "Ave", "Rd", "Ln", "Ct", "Dr", "Pl"]
AGENTS = [("Dana Whitfield", "Harbor Realty"), ("Marcus Lee", "Keystone Homes"), ("Priya Shah", "Bayview Properties"), ("Tom Rivera", "Metro Realty Group"),
          ("Alicia Brooks", "Northside Realty"), ("Jon Kim", "Summit Brokers"), ("Rosa Alvarez", "Heritage Realty")]
DESC_DISTRESSED = ["Investor special, sold as-is, needs full rehab.", "Handyman special with great bones, needs TLC.", "Estate sale, as-is condition.",
                   "Bank owned, cash preferred.", "Fixer-upper, motivated seller."]
DESC_CLEAN = ["Move-in ready with updated kitchen.", "Charming home near transit and shops.", "Well-kept home with off-street parking.", "Bright and spacious layout."]


def _seed(*parts) -> int:
    return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def demo_listings(criteria: Criteria, per_location: int = 40) -> pd.DataFrame:
    rows = []
    for loc in criteria.locations:
        city = (loc.get("city") or "").strip() or "Demo City"
        state = (loc.get("state") or "").strip().upper() or "MD"
        rng = np.random.default_rng(_seed(city, state, loc.get("zip", "")))
        lat0, lon0 = CITY_CENTERS.get((city.lower(), state), (39.2904 + rng.normal(0, 0.1), -76.6122 + rng.normal(0, 0.1)))
        zips = ZIPS.get((city.lower(), state)) or [loc.get("zip") or str(int(rng.integers(10000, 99999)))]
        cap = criteria.max_price or 400000
        floor = criteria.min_price or cap * 0.25
        zip_mult = {z: float(rng.uniform(0.7, 1.3)) for z in zips}
        ppsf_city = (cap * 0.85) / 1400
        for i in range(per_location):
            ptype = rng.choice(criteria.property_types or ["Single Family", "Townhouse"])
            land = ptype == "Land"
            z = zips[int(rng.integers(len(zips)))]
            sqft = np.nan if land else float(np.clip(rng.normal(1350, 380), 650, 3200) // 10 * 10)
            beds = np.nan if land else float(np.clip(round(sqft / 480 + rng.normal(0, .6)), 1, 6))
            baths = np.nan if land else float(np.clip(round((1 + sqft / 1300 + rng.normal(0, .4)) * 2) / 2, 1, 4))
            distressed = rng.random() < 0.38
            lot = float(rng.integers(900, 7500))
            if land:
                price = float(np.clip(lot * (cap / 6000) * zip_mult[z] * rng.lognormal(0, 0.25), 8000, None))
            else:
                price = float(ppsf_city * zip_mult[z] * sqft * (0.72 if distressed else 1.0) * rng.lognormal(0, 0.14))
            dom = int(np.clip(rng.gamma(1.6, 28) * (1.6 if distressed else 1.0), 1, 400))
            drops = int(rng.choice([0, 0, 1, 2], p=[.5, .2, .2, .1])) if dom > 30 else 0
            ltype = rng.choice(["Standard", "Foreclosure", "Short Sale"], p=[.82, .12, .06]) if distressed else "Standard"
            agent, office = AGENTS[int(rng.integers(len(AGENTS)))]
            streetno = int(rng.integers(100, 4800))
            rows.append({
                "address": f"{streetno} {rng.choice(STREETS)} {rng.choice(SUFFIXES)}", "city": city.title(), "state": state, "zip": z,
                "latitude": lat0 + rng.normal(0, 0.012), "longitude": lon0 + rng.normal(0, 0.015), "property_type": ptype, "beds": beds, "baths": baths,
                "sqft": sqft, "lot_sqft": lot, "year_built": np.nan if land else int(rng.choice(range(1900, 2010, 5))),
                "price": round(price / 500) * 500, "status": "Active", "listing_type": ltype, "days_on_market": dom,
                "price_drops": drops, "price_drop_pct": round(float(rng.uniform(0.03, 0.15)) * (drops > 0), 3),
                "mls_number": f"DEMO{int(rng.integers(100000, 999999))}", "agent_name": agent, "agent_phone": f"({int(rng.integers(201, 989))}) 555-{int(rng.integers(1000, 9999))}",
                "agent_email": f"{agent.split()[0].lower()}@example.com", "office_name": office, "url": "",
                "description": str(rng.choice(DESC_DISTRESSED if distressed else DESC_CLEAN)),
            })
    df = pd.DataFrame(rows)
    # a few deliberate duplicates so de-duplication is visible in the demo
    if len(df) > 8:
        dup = df.sample(3, random_state=1).copy()
        dup["mls_number"] = [f"DEMO-DUP{i}" for i in range(len(dup))]
        dup["price"] = dup["price"] + 1000
        df = pd.concat([df, dup], ignore_index=True)
    out = finalize(df, "Demo data (synthetic)")
    out["source"] = "Demo data (synthetic)"
    return out
