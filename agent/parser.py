"""Turn a plain-English request into structured search criteria.

The rule-based parser always works offline.  If an LLM key is configured, ``parse_with_llm`` can be used first and
its output is validated and merged; the UI always shows the interpreted criteria so the user can correct them.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .models import Criteria, PROPERTY_TYPES
from .presets import CITY_CENTERS, REGION_ALIASES

STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO", "connecticut": "CT",
    "delaware": "DE", "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI",
    "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH",
    "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN",
    "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI",
    "wyoming": "WY", "district of columbia": "DC",
}
ABBRS = set(STATES.values())
TYPE_WORDS = {
    "Single Family": ["single family", "single-family", "sfr", "sfh", "detached house", "detached"],
    "Townhouse": ["townhouse", "townhome", "town home", "row home", "rowhome", "row house", "rowhouse", "row homes"],
    "Condo": ["condo", "condominium", "co-op", "coop"],
    "Multi-Family": ["multi-family", "multifamily", "multi family", "duplex", "triplex", "fourplex", "2-4 unit"],
    "Land": ["vacant land", "land lot", "land lots", "building lot", "residential lot", "lots", " lot ", " land "],
}
DISTRESS_WORDS = ["distressed", "fixer", "fixer-upper", "needs work", "needs repair", "as-is", "as is", "tlc", "handyman", "investor special",
                  "foreclosure", "short sale", "bank owned", "bank-owned", "reo", "auction", "motivated seller", "rehab", "estate sale",
                  "needs renovation", "renovation-needed", "renovation needed"]


@dataclass
class ParseResult:
    criteria: Criteria
    interpretations: list[tuple[str, str, str]] = field(default_factory=list)   # (field, value, matched text)
    warnings: list[str] = field(default_factory=list)
    method: str = "rules"


def _money(txt: str) -> float | None:
    t = txt.lower().replace(",", "").replace("$", "").strip()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(k|m|mm|million|thousand)?$", t)
    if not m:
        return None
    v = float(m.group(1))
    unit = m.group(2)
    if unit in ("k", "thousand"):
        v *= 1_000
    elif unit in ("m", "mm", "million"):
        v *= 1_000_000
    return v


_MONEY = r"\$?\s?\d[\d,]*(?:\.\d+)?\s?(?:k|m|mm|million|thousand)?"


def _find_prices(text: str, res: ParseResult, c: Criteria):
    t = text.lower()
    m = re.search(rf"between\s+({_MONEY})\s+(?:and|to|-)\s+({_MONEY})", t)
    if m:
        lo, hi = _money(m.group(1)), _money(m.group(2))
        if lo and hi:
            c.min_price, c.max_price = min(lo, hi), max(lo, hi)
            res.interpretations += [("min_price", f"${c.min_price:,.0f}", m.group(0)), ("max_price", f"${c.max_price:,.0f}", m.group(0))]
            return
    m = re.search(rf"(\$?\d[\d,]*(?:\.\d+)?\s?(?:k|m|mm)?)\s*(?:-|to)\s*(\$?\d[\d,]*(?:\.\d+)?\s?(?:k|m|mm)?)(?!\s*(?:bed|bath|ba|br|sq))", t)
    if m and ("$" in m.group(0) or "k" in m.group(0)):
        lo, hi = _money(m.group(1)), _money(m.group(2))
        if lo and hi and max(lo, hi) >= 10000:
            c.min_price, c.max_price = min(lo, hi), max(lo, hi)
            res.interpretations += [("min_price", f"${c.min_price:,.0f}", m.group(0)), ("max_price", f"${c.max_price:,.0f}", m.group(0))]
            return
    m = re.search(rf"(?:below|under|less than|up to|max(?:imum)?|no more than|not more than|within|<=?|cap(?:ped)? at|budget(?: of)?)\s*(?:a\s+)?(?:purchase price\s+)?(?:of\s+)?({_MONEY})", t)
    if m:
        v = _money(m.group(1))
        if v:
            c.max_price = v
            res.interpretations.append(("max_price", f"${v:,.0f}", m.group(0).strip()))
    m = re.search(rf"(?:over|above|more than|at least|minimum|min|from|starting at)\s*({_MONEY})(?!\s*(?:bed|bath|ba|br|sq))", t)
    if m:
        v = _money(m.group(1))
        if v and v >= 10000:
            c.min_price = v
            res.interpretations.append(("min_price", f"${v:,.0f}", m.group(0).strip()))


def _find_rooms(text: str, res: ParseResult, c: Criteria):
    t = text.lower()
    m = re.search(r"(\d+(?:\.\d)?)\s*\+?\s*(?:or more\s+)?(?:bed(?:room)?s?|br|bd)\b", t) or \
        re.search(r"(?:at least|minimum|min)\s*(\d+(?:\.\d)?)\s*(?:bed(?:room)?s?|br|bd)\b", t)
    if m:
        c.min_beds = float(m.group(1))
        res.interpretations.append(("min_beds", f"{c.min_beds:g}", m.group(0)))
    m = re.search(r"(\d+(?:\.\d)?)\s*\+?\s*(?:or more\s+)?(?:bath(?:room)?s?|ba)\b", t) or \
        re.search(r"(?:at least|minimum|min)\s*(\d+(?:\.\d)?)\s*(?:bath(?:room)?s?|ba)\b", t)
    if m:
        c.min_baths = float(m.group(1))
        res.interpretations.append(("min_baths", f"{c.min_baths:g}", m.group(0)))
    m = re.search(r"(\d[\d,]*)\s*\+?\s*(?:sq\.?\s?ft|sqft|square feet|sf)\b", t)
    if m:
        c.min_sqft = float(m.group(1).replace(",", ""))
        res.interpretations.append(("min_sqft", f"{c.min_sqft:,.0f}", m.group(0)))


def _find_locations(text: str, res: ParseResult, c: Criteria):
    t = text.lower()
    locs: list[dict] = []
    for region, (_st, region_locs) in REGION_ALIASES.items():
        if region in t:
            locs += [dict(x) for x in region_locs]
            res.interpretations.append(("locations", f"{region.title()} ({len(region_locs)} cities)", region))
    for z in re.findall(r"\b(\d{5})\b", text):
        if not any(x["zip"] == z for x in locs):
            locs.append({"city": "", "state": "", "zip": z})
            res.interpretations.append(("zip", z, z))
    # "City, ST" or "City, State"
    for m in re.finditer(r"([A-Z][A-Za-z.'\-]+(?:\s+[A-Z][A-Za-z.'\-]+){0,2}),?\s+(" + "|".join(sorted(STATES, key=len, reverse=True)) + r"|[A-Z]{2})\b", text):
        city, st = m.group(1).strip(), m.group(2).strip()
        st_abbr = STATES.get(st.lower(), st.upper())
        if st_abbr in ABBRS:
            city = re.sub(r"^(?:in|near|around|within|across|find|search)\s+", "", city, flags=re.I)
            if city and not any(x["city"].lower() == city.lower() and x["state"] == st_abbr for x in locs):
                locs.append({"city": city, "state": st_abbr, "zip": ""})
                res.interpretations.append(("location", f"{city}, {st_abbr}", m.group(0)))
    if not locs:   # known cities without a state
        for (city, st) in CITY_CENTERS:
            if re.search(rf"\b{re.escape(city)}\b", t):
                locs.append({"city": city.title(), "state": st, "zip": ""})
                res.interpretations.append(("location", f"{city.title()}, {st}", city))
        if not locs:
            for name, abbr in STATES.items():
                if re.search(rf"\b{name}\b", t):
                    res.warnings.append(f"Only a state ({abbr}) was found; add a city or ZIP code to search.")
    if locs:
        c.locations = locs


def _find_types(text: str, res: ParseResult, c: Criteria):
    t = f" {text.lower()} "
    found = []
    for ptype, words in TYPE_WORDS.items():
        for w in words:
            if w in t:
                found.append(ptype)
                res.interpretations.append(("property_type", ptype, w.strip()))
                break
    if found:
        c.property_types = [p for p in PROPERTY_TYPES if p in found]


def _find_strategy(text: str, res: ParseResult, c: Criteria):
    t = text.lower()
    if any(w in t for w in ("ground-up", "ground up", "development", "build ", "land lot", "vacant land", "building lot")):
        c.strategy = "ground_up"
    elif any(w in t for w in ("rental", "buy and hold", "buy-and-hold", "dscr", "brrrr", "cash flow", "landlord")):
        c.strategy = "rental"
    elif any(w in t for w in ("flip", "rehab", "fixer", "renovat", "distressed")):
        c.strategy = "fix_and_flip"
    else:
        return
    res.interpretations.append(("strategy", c.strategy.replace("_", " "), "strategy keywords"))
    if c.strategy == "ground_up" and not c.property_types:
        c.property_types = ["Land"]
    if c.strategy == "rental":
        c.prefer_distressed = False


def _find_misc(text: str, res: ParseResult, c: Criteria):
    t = text.lower()
    kws = sorted({w for w in DISTRESS_WORDS if w in t})
    if kws:
        c.keywords = kws
        c.prefer_distressed = True
        res.interpretations.append(("keywords", ", ".join(kws), "distress words"))
    m = re.search(r"(?:on (?:the )?market|listed)\s*(?:for\s*)?(?:more than|over|at least)?\s*(\d+)\s*\+?\s*days", t) or \
        re.search(r"(\d+)\s*\+\s*days on market", t)
    if m:
        c.min_dom = int(m.group(1))
        res.interpretations.append(("min_dom", str(c.min_dom), m.group(0)))
    if re.search(r"\b(new listings?|just listed|listed (?:this|last) week)\b", t):
        c.max_dom = 14
        res.interpretations.append(("max_dom", "14", "new listings"))
    m = re.search(r"built (?:before|prior to)\s*(\d{4})", t)
    if m:
        c.max_year_built = int(m.group(1)) - 1
        res.interpretations.append(("max_year_built", str(c.max_year_built), m.group(0)))
    m = re.search(r"built (?:after|since)\s*(\d{4})", t)
    if m:
        c.min_year_built = int(m.group(1)) + 1
        res.interpretations.append(("min_year_built", str(c.min_year_built), m.group(0)))
    if re.search(r"no hoa|without hoa|exclude hoa", t):
        c.exclude_hoa = True
        res.interpretations.append(("exclude_hoa", "yes", "no HOA"))
    if re.search(r"\b(not distressed|move[- ]in ready|turnkey)\b", t):
        c.prefer_distressed = False


def parse_rules(text: str) -> ParseResult:
    c = Criteria(text=text.strip(), locations=[])
    res = ParseResult(criteria=c)
    if not text.strip():
        res.warnings.append("Describe what you are looking for, e.g. 'fix-and-flip homes in Baltimore, MD under $250,000, 3+ beds'.")
        c.locations = [{"city": "Baltimore", "state": "MD", "zip": ""}]
        return res
    _find_locations(text, res, c)
    _find_types(text, res, c)
    _find_strategy(text, res, c)
    _find_prices(text, res, c)
    _find_rooms(text, res, c)
    _find_misc(text, res, c)
    if not c.locations:
        res.warnings.append("No location recognised. Add a city and state (e.g. 'Baltimore, MD') or a ZIP code.")
    if c.max_price is None and c.min_price is None:
        res.warnings.append("No price limit found. Add one (e.g. 'under $250,000') to keep the search focused.")
    return res


LLM_SYSTEM = (
    "You convert real-estate deal-sourcing requests into JSON. Return ONLY a JSON object with keys: strategy "
    "(fix_and_flip|rental|ground_up), locations (list of {city,state(2-letter),zip}), max_price, min_price, min_beds, min_baths, min_sqft, "
    "property_types (subset of Single Family, Townhouse, Condo, Multi-Family, Land), min_year_built, max_year_built, min_dom, max_dom, "
    "prefer_distressed (bool), keywords (list of strings), exclude_hoa (bool). Use null for anything not stated. Never invent values.")


def parse_with_llm(text: str, provider: str, api_key: str, model: str | None = None, timeout: int = 40) -> ParseResult:
    """Optional LLM parse. Raises on failure so the caller can fall back to ``parse_rules``."""
    import requests
    if provider == "anthropic":
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=timeout,
                          headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": model or "claude-sonnet-5-6", "max_tokens": 800, "system": LLM_SYSTEM,
                                "messages": [{"role": "user", "content": text}]})
        r.raise_for_status()
        raw = "".join(b.get("text", "") for b in r.json().get("content", []))
    elif provider == "openai":
        r = requests.post("https://api.openai.com/v1/chat/completions", timeout=timeout,
                          headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                          json={"model": model or "gpt-4o-mini", "response_format": {"type": "json_object"},
                                "messages": [{"role": "system", "content": LLM_SYSTEM}, {"role": "user", "content": text}]})
        r.raise_for_status()
        raw = r.json()["choices"][0]["message"]["content"]
    else:
        raise ValueError(f"Unknown LLM provider: {provider}")
    return result_from_llm_json(raw, text)


def result_from_llm_json(raw: str, text: str) -> ParseResult:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ValueError("LLM did not return JSON")
    data = json.loads(m.group(0))
    base = parse_rules(text)             # rules fill anything the LLM leaves out
    c = base.criteria
    res = ParseResult(criteria=c, method="llm+rules", warnings=base.warnings)
    if data.get("strategy") in ("fix_and_flip", "rental", "ground_up"):
        c.strategy = data["strategy"]
    locs = []
    for loc in data.get("locations") or []:
        if isinstance(loc, dict) and (loc.get("city") or loc.get("zip")):
            locs.append({"city": str(loc.get("city") or "").strip(), "state": str(loc.get("state") or "").upper()[:2], "zip": str(loc.get("zip") or "")})
    if locs:
        c.locations = locs
    for key in ("max_price", "min_price", "min_beds", "min_baths", "min_sqft", "min_year_built", "max_year_built", "min_dom", "max_dom"):
        v = data.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            setattr(c, key, v)
    types = [t for t in (data.get("property_types") or []) if t in PROPERTY_TYPES]
    if types:
        c.property_types = types
    if isinstance(data.get("prefer_distressed"), bool):
        c.prefer_distressed = data["prefer_distressed"]
    if isinstance(data.get("exclude_hoa"), bool):
        c.exclude_hoa = data["exclude_hoa"]
    if data.get("keywords"):
        c.keywords = [str(k) for k in data["keywords"]][:12]
    res.interpretations = base.interpretations + [("parsed by", "LLM (validated against rules)", "")]
    return res
