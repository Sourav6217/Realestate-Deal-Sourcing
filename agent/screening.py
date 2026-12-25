"""De-duplication, tracker overlap and hard-filter screening."""
from __future__ import annotations

import io

import numpy as np
import pandas as pd

from .models import Criteria
from .normalize import address_key, to_num

COMPLETENESS_FIELDS = ["address", "city", "zip", "price", "beds", "baths", "sqft", "year_built", "property_type", "days_on_market", "agent_name"]


def completeness(df: pd.DataFrame) -> pd.Series:
    cols = [c for c in COMPLETENESS_FIELDS if c in df.columns]
    present = pd.DataFrame({c: df[c].notna() & df[c].astype(str).str.strip().ne("") & df[c].astype(str).ne("nan") for c in cols})
    return present.mean(axis=1)


def dedupe(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Keep the most complete record per address; return (unique, removed)."""
    if df.empty:
        return df, df.assign(duplicate_of="")
    d = df.copy()
    d["_key"] = [address_key(a, c, z) for a, c, z in zip(d["address"], d["city"], d["zip"])]
    d["_comp"] = completeness(d)
    d = d.sort_values(["_key", "_comp"], ascending=[True, False])
    dup_mask = d.duplicated("_key", keep="first")
    first_addr = d.drop_duplicates("_key").set_index("_key")["address"]
    removed = d[dup_mask].copy()
    removed["duplicate_of"] = removed["_key"].map(first_addr)
    unique = d[~dup_mask].drop(columns=["_key", "_comp"]).sort_index()
    return unique.reset_index(drop=True), removed.drop(columns=["_key", "_comp"]).reset_index(drop=True)


TRACKER_SHEETS = ["houses", "homes", "past houses", "open houses", "land", "lots"]


def load_tracker_keys(file_bytes: bytes) -> dict[str, str]:
    """address key -> sheet name, read from the team's tracker workbook (Houses / Past Houses / Open Houses tabs)."""
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    keys: dict[str, str] = {}
    for ws in wb.worksheets:
        if ws.title.strip().lower() not in TRACKER_SHEETS:
            continue
        rows = list(ws.iter_rows(values_only=True))
        hdr_i, cols = None, {}
        for i, r in enumerate(rows[:12]):
            low = [str(v).strip().lower() if v is not None else "" for v in r]
            if "address" in low:
                hdr_i = i
                cols = {name: j for j, name in enumerate(low) if name}
                break
        if hdr_i is None:
            continue
        ai = cols["address"]
        ci, zi = cols.get("city"), cols.get("zip code", cols.get("zip"))
        for r in rows[hdr_i + 1:]:
            if ai >= len(r) or not r[ai]:
                continue
            city = r[ci] if ci is not None and ci < len(r) else ""
            z = r[zi] if zi is not None and zi < len(r) else ""
            z = "" if z is None else str(int(z)) if isinstance(z, float) and z == z else str(z)
            keys[address_key(str(r[ai]), city, z)] = ws.title
            keys.setdefault(address_key(str(r[ai]), city, ""), ws.title)
    return keys


def mark_tracked(df: pd.DataFrame, keys: dict[str, str]) -> pd.DataFrame:
    d = df.copy()
    k1 = [address_key(a, c, z) for a, c, z in zip(d["address"], d["city"], d["zip"])]
    k2 = [address_key(a, c, "") for a, c in zip(d["address"], d["city"])]
    d["tracked_in"] = [keys.get(a) or keys.get(b) or "" for a, b in zip(k1, k2)]
    return d


def apply_filters(df: pd.DataFrame, c: Criteria, restrict_locations: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hard filters.  Returns (kept, rejected) where rejected has a ``reject_reason``."""
    if df.empty:
        return df, df.assign(reject_reason="")
    d = df.copy()
    reason = pd.Series("", index=d.index)

    def rej(mask, text):
        nonlocal reason
        m = mask & (reason == "")
        reason = reason.mask(m, text)

    if c.status and d["status"].astype(str).str.len().gt(0).any():
        rej(d["status"].astype(str).str.len().gt(0) & (d["status"].astype(str).str.lower() != c.status.lower()), "Status is not " + c.status)
    rej(d["price"].isna() | (d["price"] <= 0), "No price")
    if c.max_price:
        rej(d["price"] > c.max_price, f"Price above ${c.max_price:,.0f}")
    if c.min_price:
        rej(d["price"] < c.min_price, f"Price below ${c.min_price:,.0f}")
    if c.property_types:
        known = d["property_type"].astype(str).str.len() > 0
        rej(known & ~d["property_type"].isin(c.property_types), "Property type not selected")
    land_only = c.property_types == ["Land"]
    if not land_only:
        if c.min_beds:
            rej(d["beds"].notna() & (d["beds"] < c.min_beds), f"Fewer than {c.min_beds:g} bedrooms")
        if c.min_baths:
            rej(d["baths"].notna() & (d["baths"] < c.min_baths), f"Fewer than {c.min_baths:g} bathrooms")
        if c.min_sqft:
            rej(d["sqft"].notna() & (d["sqft"] < c.min_sqft), f"Under {c.min_sqft:,.0f} sq ft")
        if c.max_sqft:
            rej(d["sqft"].notna() & (d["sqft"] > c.max_sqft), f"Over {c.max_sqft:,.0f} sq ft")
    if c.min_year_built:
        rej(d["year_built"].notna() & (d["year_built"] < c.min_year_built), f"Built before {c.min_year_built}")
    if c.max_year_built:
        rej(d["year_built"].notna() & (d["year_built"] > c.max_year_built), f"Built after {c.max_year_built}")
    if c.min_dom is not None:
        rej(d["days_on_market"].notna() & (d["days_on_market"] < c.min_dom), f"On market under {c.min_dom} days")
    if c.max_dom is not None:
        rej(d["days_on_market"].notna() & (d["days_on_market"] > c.max_dom), f"On market over {c.max_dom} days")
    if c.exclude_hoa:
        rej(d["hoa_fee"].notna() & (d["hoa_fee"] > 0), "Has HOA fee")
    if restrict_locations and c.locations:
        cities = {(l.get("city", "").lower(), l.get("state", "").upper()) for l in c.locations if l.get("city")}
        zips = {l["zip"] for l in c.locations if l.get("zip")}
        in_loc = d.apply(lambda r: (r["zip"] in zips) or ((str(r["city"]).lower(), str(r["state"]).upper()) in cities)
                         or ((str(r["city"]).lower(), "") in cities), axis=1)
        rej(~in_loc, "Outside the selected locations")
    d["reject_reason"] = reason
    return d[reason == ""].drop(columns="reject_reason").reset_index(drop=True), d[reason != ""].reset_index(drop=True)
