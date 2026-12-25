"""Normalise listings from any source into one canonical table; address keys; verification links."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import quote_plus

import numpy as np
import pandas as pd

from .models import LISTING_COLUMNS

SUFFIX = {"street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln", "court": "ct", "place": "pl", "boulevard": "blvd",
          "terrace": "ter", "circle": "cir", "highway": "hwy", "parkway": "pkwy", "trail": "trl", "way": "way", "square": "sq"}
DIRS = {"north": "n", "south": "s", "east": "e", "west": "w", "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw"}

UPLOAD_ALIASES = {
    "address": ["address", "street", "street address", "property address", "address line 1", "addressline1", "formattedaddress", "full address"],
    "city": ["city", "town", "municipality"],
    "state": ["state", "st", "state code"],
    "zip": ["zip", "zip code", "zipcode", "postal code", "postal", "zip5"],
    "county": ["county"],
    "latitude": ["latitude", "lat"],
    "longitude": ["longitude", "lng", "lon", "long"],
    "property_type": ["property type", "propertytype", "type", "structure type", "style"],
    "beds": ["beds", "bedrooms", "bd", "br", "bed"],
    "baths": ["baths", "bathrooms", "ba", "bath", "baths total"],
    "sqft": ["sqft", "sq ft", "square feet", "squarefootage", "living area", "square footage", "above grade fin sqft", "gla"],
    "lot_sqft": ["lot sqft", "lot size", "lotsize", "lot", "lot area"],
    "year_built": ["year built", "yearbuilt", "built", "year"],
    "price": ["price", "list price", "listing price", "asking price", "listprice", "current price"],
    "status": ["status", "listing status"],
    "listing_type": ["listing type", "listingtype", "sale type", "saletype"],
    "days_on_market": ["days on market", "dom", "daysonmarket", "cdom", "days"],
    "listed_date": ["listed date", "listeddate", "list date", "listing date", "date listed"],
    "mls_number": ["mls", "mls #", "mls number", "mls id", "mlsnumber", "listing id"],
    "agent_name": ["listing agent", "agent", "agent name", "listing agent name"],
    "agent_phone": ["agent phone", "listing agent phone", "phone"],
    "agent_email": ["agent email", "listing agent email", "email"],
    "office_name": ["office", "brokerage", "listing office", "office name", "listing brokerage"],
    "url": ["url", "link", "listing url", "listing link", "zillow", "zillow link"],
    "description": ["description", "remarks", "public remarks", "agent remarks", "listing description"],
    "hoa_fee": ["hoa", "hoa fee", "hoa dues"],
}


def _clean_header(h) -> str:
    return re.sub(r"\s+", " ", str(h).strip().lower().replace("_", " "))


def to_num(v) -> float:
    """First number found in a messy cell ('$499,999 (Zillow shows $560k)' -> 499999)."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return np.nan
    if isinstance(v, (int, float, np.number)):
        return float(v)
    s = str(v).replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?\s*(k|m)?\b", s.lower())
    if not m:
        return np.nan
    num = float(re.search(r"-?\d+(?:\.\d+)?", m.group(0)).group(0))
    unit = m.group(1)
    if unit == "k":
        num *= 1_000
    elif unit == "m":
        num *= 1_000_000
    return num


def address_key(address, city="", zip_code="") -> str:
    """Stable key for duplicate detection: street (standardised) + zip5 (or city)."""
    a = str(address or "").lower()
    a = re.sub(r"\b(apt|unit|ste|suite|#)\s*[\w-]+", " ", a)
    a = re.sub(r"[^a-z0-9 ]", " ", a)
    toks = []
    for t in a.split():
        toks.append(DIRS.get(t, SUFFIX.get(t, t)))
    street = " ".join(toks)
    z = re.sub(r"\D", "", str(zip_code or ""))[:5]
    tail = z if len(z) == 5 else re.sub(r"[^a-z]", "", str(city or "").lower())
    return f"{street}|{tail}"


def listing_id(source: str, address: str, zip_code: str, mls: str = "") -> str:
    base = f"{source}|{mls}|{address_key(address, '', zip_code)}"
    return hashlib.md5(base.encode()).hexdigest()[:12]


def _coerce(df: pd.DataFrame) -> pd.DataFrame:
    for c in ["beds", "baths", "sqft", "lot_sqft", "year_built", "price", "days_on_market", "price_drops", "price_drop_pct",
              "hoa_fee", "latitude", "longitude"]:
        df[c] = df[c].map(to_num) if c in ("price", "sqft", "lot_sqft", "hoa_fee", "beds", "baths") else pd.to_numeric(df[c], errors="coerce")
    df["zip"] = df["zip"].astype(str).str.extract(r"(\d{5})", expand=False).fillna("")
    for c in ["address", "city", "state", "county", "property_type", "status", "listing_type", "mls_number", "agent_name",
              "agent_phone", "agent_email", "office_name", "url", "description", "source", "listed_date", "last_seen"]:
        df[c] = df[c].fillna("").astype(str).str.strip().replace({"nan": "", "None": ""})
    df["state"] = df["state"].str.upper().str[:2]
    return df


def finalize(df: pd.DataFrame, source: str) -> pd.DataFrame:
    for c in LISTING_COLUMNS:
        if c not in df.columns:
            df[c] = np.nan
    df["source"] = df["source"].where(df["source"].astype(str).str.len() > 0, source) if "source" in df else source
    df["retrieved_at"] = df["retrieved_at"].where(df["retrieved_at"].notna(), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    df = _coerce(df)
    df["price_drops"] = df["price_drops"].fillna(0)
    df["price_drop_pct"] = df["price_drop_pct"].fillna(0.0)
    ids = [listing_id(s, a, z, m) for s, a, z, m in zip(df["source"], df["address"], df["zip"], df["mls_number"])]
    df["listing_id"] = ids
    return df[LISTING_COLUMNS].reset_index(drop=True)


def normalize_upload(raw: pd.DataFrame, source: str = "Uploaded file") -> tuple[pd.DataFrame, dict]:
    """Map arbitrary column names (MLS export, the team's tracker, ...) to the canonical schema."""
    headers = {c: _clean_header(c) for c in raw.columns}
    rename, used = {}, set()
    for canon, aliases in UPLOAD_ALIASES.items():
        for col, h in headers.items():
            if col in rename or canon in used:
                continue
            if h in aliases:
                rename[col] = canon
                used.add(canon)
                break
    df = raw.rename(columns=rename)[list(rename.values())].copy()
    if "address" not in df.columns:
        raise ValueError("The file needs an address column (e.g. 'Address').")
    df = df[df["address"].astype(str).str.strip().ne("") & df["address"].notna()]
    # split "123 Main St, Baltimore, MD 21224" when city/state/zip are missing
    for i, row in df.iterrows():
        a = str(row["address"])
        if ("city" not in df.columns or not str(row.get("city", "")).strip()) and a.count(",") >= 2:
            parts = [p.strip() for p in a.split(",")]
            df.at[i, "address"] = parts[0]
            if "city" not in df.columns:
                df["city"] = ""
            df.at[i, "city"] = parts[1]
            m = re.search(r"([A-Z]{2})\s*(\d{5})?", parts[2])
            if m:
                if "state" not in df.columns:
                    df["state"] = ""
                df.at[i, "state"] = m.group(1)
                if m.group(2):
                    if "zip" not in df.columns:
                        df["zip"] = ""
                    df.at[i, "zip"] = m.group(2)
    report = {"rows_in": int(len(raw)), "mapped_columns": {str(k): v for k, v in rename.items()},
              "unmapped_columns": [str(c) for c in raw.columns if c not in rename]}
    out = finalize(df, source)
    report["rows_out"] = int(len(out))
    return out, report


def price_drop_stats(history: dict | None, current_price: float | None) -> tuple[int, float]:
    """(number of price reductions, % drop from the highest price seen) from a RentCast-style history dict."""
    if not isinstance(history, dict) or not history:
        return 0, 0.0
    pts = []
    for d, ev in history.items():
        if isinstance(ev, dict) and ev.get("price"):
            pts.append((str(d), float(ev["price"])))
    pts.sort()
    drops = sum(1 for (_, a), (_, b) in zip(pts, pts[1:]) if b < a)
    top = max([p for _, p in pts] + ([float(current_price)] if current_price else []))
    pct = (top - float(current_price)) / top if current_price and top and top > float(current_price) else 0.0
    return drops, float(pct)


def rentcast_to_row(item: dict) -> dict:
    agent = item.get("listingAgent") or {}
    office = item.get("listingOffice") or {}
    hoa = item.get("hoa") or {}
    drops, pct = price_drop_stats(item.get("history"), item.get("price"))
    return {
        "address": item.get("addressLine1") or item.get("formattedAddress", ""), "city": item.get("city"), "state": item.get("state"),
        "zip": item.get("zipCode"), "county": item.get("county"), "latitude": item.get("latitude"), "longitude": item.get("longitude"),
        "property_type": item.get("propertyType"), "beds": item.get("bedrooms"), "baths": item.get("bathrooms"),
        "sqft": item.get("squareFootage"), "lot_sqft": item.get("lotSize"), "year_built": item.get("yearBuilt"),
        "price": item.get("price"), "status": item.get("status"), "listing_type": item.get("listingType"),
        "days_on_market": item.get("daysOnMarket"), "listed_date": item.get("listedDate"), "last_seen": item.get("lastSeenDate"),
        "price_drops": drops, "price_drop_pct": pct, "hoa_fee": hoa.get("fee") if isinstance(hoa, dict) else np.nan,
        "mls_number": item.get("mlsNumber"), "agent_name": agent.get("name"), "agent_phone": agent.get("phone"),
        "agent_email": agent.get("email"), "office_name": office.get("name"), "url": "", "description": item.get("description", ""),
    }


def verification_links(row) -> dict:
    """Manual verification links (we do not scrape portals; these open a search for the address)."""
    full = f"{row['address']}, {row['city']}, {row['state']} {row['zip']}".strip(" ,")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", full).strip("-")
    return {
        "Zillow": f"https://www.zillow.com/homes/{slug}_rb/",
        "Google Maps": f"https://www.google.com/maps/search/?api=1&query={quote_plus(full)}",
        "Google search": f"https://www.google.com/search?q={quote_plus(full + ' for sale')}",
    }
