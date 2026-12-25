"""Listing providers: RentCast API, uploaded files and demo data.

Note on data sources: portals such as Zillow, Redfin and Realtor.com restrict automated access in their terms, so this app does not
scrape them.  Use a licensed data API (RentCast here), an MLS/broker export (upload) or the demo data.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from .models import Criteria
from .normalize import finalize, rentcast_to_row

RENTCAST_BASE = "https://api.rentcast.io/v1"
RENTCAST_PROP_TYPES = {"Single Family", "Condo", "Townhouse", "Manufactured", "Multi-Family", "Apartment", "Land"}


@dataclass
class SearchMeta:
    source: str = ""
    requests_used: int = 0
    cache_hits: int = 0
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    params_log: list[dict] = field(default_factory=list)
    per_location: dict[str, int] = field(default_factory=dict)


class ProviderError(Exception):
    pass


def default_http_get(url: str, params: dict, headers: dict, timeout: int = 30) -> tuple[int, object]:
    import requests
    r = requests.get(url, params=params, headers=headers, timeout=timeout)
    try:
        body = r.json()
    except ValueError:
        body = {"message": r.text[:300]}
    return r.status_code, body


def estimate_requests(criteria: Criteria, max_pages: int) -> tuple[int, int]:
    """(minimum, maximum) number of API requests a search can use."""
    n = max(len(criteria.locations), 1)
    return n, n * max_pages


def _location_params(loc: dict) -> dict:
    if loc.get("zip"):
        return {"zipCode": loc["zip"]}
    p = {"city": loc.get("city", "")}
    if loc.get("state"):
        p["state"] = loc["state"]
    return p


def search_rentcast(criteria: Criteria, api_key: str, max_pages: int = 3, page_size: int = 500, price_prefilter: bool = True,
                    http_get: Callable | None = None, sleep: Callable = time.sleep) -> tuple[pd.DataFrame, SearchMeta]:
    """Active sale listings from RentCast for every location in the criteria."""
    if not api_key:
        raise ProviderError("No RentCast API key. Add it in the sidebar or in the app secrets (RENTCAST_API_KEY).")
    http_get = http_get or default_http_get
    meta = SearchMeta(source="RentCast API")
    headers = {"Accept": "application/json", "X-Api-Key": api_key}
    items: list[dict] = []
    single_type = criteria.property_types[0] if len(criteria.property_types) == 1 and criteria.property_types[0] in RENTCAST_PROP_TYPES else None
    if len(criteria.property_types) > 1:
        meta.notes.append("Several property types selected: filtered after download (1 API call per page).")
    use_price = price_prefilter and criteria.max_price
    for loc in criteria.locations:
        label = loc.get("zip") or f"{loc.get('city')}, {loc.get('state')}"
        got = 0
        for page in range(max_pages):
            params = {**_location_params(loc), "status": criteria.status or "Active", "limit": page_size, "offset": page * page_size}
            if single_type:
                params["propertyType"] = single_type
            if use_price:
                params["price"] = f"{int(criteria.min_price or 0)}-{int(criteria.max_price)}"
            status, body = _call(http_get, f"{RENTCAST_BASE}/listings/sale", params, headers, meta, sleep)
            if status == 400 and "price" in params:           # price range syntax rejected: retry without the server-side filter
                meta.notes.append("RentCast rejected the price pre-filter; retried without it (filtering locally).")
                use_price = False
                params.pop("price")
                status, body = _call(http_get, f"{RENTCAST_BASE}/listings/sale", params, headers, meta, sleep)
            if status != 200 or not isinstance(body, list):
                msg = body.get("message") if isinstance(body, dict) else str(body)[:200]
                meta.errors.append(f"{label}: HTTP {status} {msg}")
                if status in (401, 403):
                    raise ProviderError(f"RentCast rejected the API key (HTTP {status}). Check the key and your plan.")
                break
            items += body
            got += len(body)
            if len(body) < page_size:
                break
            if page == max_pages - 1:
                meta.notes.append(f"{label}: stopped at {max_pages} page(s); more listings may exist. Narrow the filters or raise the page limit.")
        meta.per_location[label] = got
    df = pd.DataFrame([rentcast_to_row(i) for i in items])
    if df.empty:
        return finalize(pd.DataFrame(columns=["address"]), "RentCast API"), meta
    return finalize(df, "RentCast API"), meta


def _call(http_get, url, params, headers, meta: SearchMeta, sleep):
    for attempt in range(3):
        meta.requests_used += 1
        meta.params_log.append(dict(params))
        status, body = http_get(url, params, headers)
        if status == 429 and attempt < 2:                      # rate limited: back off and retry
            sleep(1.5 * (attempt + 1))
            continue
        return status, body
    return status, body
