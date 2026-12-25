"""Preliminary deal score (0-100).  This is NOT an ARV: it ranks listings using only listing-level signals.

value       how far the asking $/sqft sits below the local median $/sqft of the other listings in the search
motivation  days on market and price reductions (signals of a motivated seller)
distress    foreclosure / short-sale listing types, distress words in the description, older housing stock
fit         headroom below your max price and extra beds/baths beyond the minimum
The score is multiplied by a small data-completeness factor so listings with missing fields do not outrank complete ones.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .models import Criteria
from .parser import DISTRESS_WORDS
from .screening import completeness

DISTRESS_TYPES = ("foreclosure", "short sale", "reo", "bank owned", "auction")


@dataclass
class Weights:
    value: float = 35.0
    motivation: float = 25.0
    distress: float = 20.0
    fit: float = 20.0

    def normalised(self) -> "Weights":
        t = (self.value + self.motivation + self.distress + self.fit) or 1.0
        return Weights(self.value / t, self.motivation / t, self.distress / t, self.fit / t)


def _clip(s, lo=0.0, hi=100.0):
    return s.clip(lower=lo, upper=hi)


def market_ppsf(market: pd.DataFrame, target: pd.DataFrame, land: bool = False) -> pd.Series:
    """Median $/sqft (or $/lot sqft for land) for each row's ZIP, falling back to city, then the whole search."""
    area = "lot_sqft" if land else "sqft"
    m = market[(market[area] > 0) & (market["price"] > 0)].copy()
    if not land and "property_type" in m:
        m = m[m["property_type"] != "Land"]
    m["ppsf"] = m["price"] / m[area]
    overall = m["ppsf"].median() if len(m) else np.nan
    by_zip = m.groupby("zip")["ppsf"].agg(["median", "size"])
    by_city = m.groupby(["city", "state"])["ppsf"].agg(["median", "size"])
    out = []
    for z, c, s in zip(target["zip"], target["city"], target["state"]):
        if z in by_zip.index and by_zip.loc[z, "size"] >= 5:
            out.append(by_zip.loc[z, "median"])
        elif (c, s) in by_city.index and by_city.loc[(c, s), "size"] >= 5:
            out.append(by_city.loc[(c, s), "median"])
        else:
            out.append(overall)
    return pd.Series(out, index=target.index, dtype=float)


def score_listings(df: pd.DataFrame, market: pd.DataFrame, c: Criteria, weights: Weights | None = None) -> pd.DataFrame:
    if df.empty:
        return df.assign(deal_score=[], tier=[], reasons=[], flags=[])
    w = (weights or Weights()).normalised()
    d = df.copy()
    land = c.property_types == ["Land"] or c.strategy == "ground_up"
    area = d["lot_sqft"] if land else d["sqft"]
    d["ppsf"] = np.where(area > 0, d["price"] / area, np.nan)
    d["market_ppsf"] = market_ppsf(market, d, land)
    d["discount_pct"] = (d["market_ppsf"] - d["ppsf"]) / d["market_ppsf"]

    value = _clip(50 + d["discount_pct"].fillna(-0.1) * 150)
    dom = d["days_on_market"].fillna(0)
    motivation = _clip(np.minimum(dom / 90, 1) * 60 + np.minimum(d["price_drop_pct"].fillna(0) / 0.10, 1) * 30 + np.minimum(d["price_drops"].fillna(0), 2) * 5)
    ltype = d["listing_type"].astype(str).str.lower()
    desc = d["description"].astype(str).str.lower()
    type_hit = ltype.apply(lambda t: any(x in t for x in DISTRESS_TYPES))
    kw = list(dict.fromkeys(DISTRESS_WORDS + [k.lower() for k in c.keywords]))
    kw_hits = desc.apply(lambda t: sum(1 for k in kw if k in t))
    old = d["year_built"].fillna(2000) < 1950
    distress = _clip(type_hit * 70 + np.minimum(kw_hits, 3) * 15 + old * 15)
    if not c.prefer_distressed:
        distress = distress * 0.0
    headroom = ((c.max_price - d["price"]) / c.max_price).clip(lower=0) if c.max_price else pd.Series(0.3, index=d.index)
    bonus = pd.Series(0.0, index=d.index)
    if c.min_beds:
        bonus += np.minimum((d["beds"].fillna(c.min_beds) - c.min_beds), 2) * 8
    if c.min_baths:
        bonus += np.minimum((d["baths"].fillna(c.min_baths) - c.min_baths), 2) * 6
    fit = _clip(45 + headroom * 60 + bonus)
    comp = completeness(d)
    base = w.value * value + w.motivation * motivation + w.distress * distress + w.fit * fit
    if not c.prefer_distressed:                       # redistribute the distress weight when it is not wanted
        base = (w.value * value + w.motivation * motivation + w.fit * fit) / max(1 - w.distress, 0.01)
    d["score_value"], d["score_motivation"], d["score_distress"], d["score_fit"] = value.round(0), motivation.round(0), distress.round(0), fit.round(0)
    d["completeness"] = comp.round(2)
    d["deal_score"] = (base * (0.85 + 0.15 * comp)).round(0).clip(0, 100)
    d["tier"] = np.where(d["deal_score"] >= 70, "A", np.where(d["deal_score"] >= 55, "B", "C"))

    reasons, flags = [], []
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    for i, r in d.iterrows():
        rs, fl = [], []
        if pd.notna(r["discount_pct"]) and r["discount_pct"] >= 0.10:
            rs.append(f"{r['discount_pct']:.0%} below area median $/sqft")
        elif pd.notna(r["discount_pct"]) and r["discount_pct"] <= -0.15:
            fl.append(f"{-r['discount_pct']:.0%} above area $/sqft")
        if pd.notna(r["days_on_market"]) and r["days_on_market"] >= 45:
            rs.append(f"{int(r['days_on_market'])} days on market")
        if r["price_drops"] and r["price_drops"] > 0:
            rs.append(f"{int(r['price_drops'])} price cut(s)" + (f" ({r['price_drop_pct']:.0%} total)" if r["price_drop_pct"] else ""))
        if type_hit[i]:
            rs.append(str(r["listing_type"]))
        if kw_hits[i] > 0 and c.prefer_distressed:
            rs.append("distress wording in remarks")
        if pd.notna(r["year_built"]) and r["year_built"] < 1950 and c.prefer_distressed:
            rs.append(f"built {int(r['year_built'])}")
        if c.max_price and pd.notna(r["price"]) and r["price"] <= c.max_price * 0.7:
            rs.append("well under your price cap")
        if pd.isna(r["sqft"]) and not land:
            fl.append("no sq ft")
        if pd.isna(r["beds"]) and not land:
            fl.append("beds unknown")
        if pd.notna(r.get("hoa_fee")) and r["hoa_fee"] > 0:
            fl.append(f"HOA ${r['hoa_fee']:,.0f}/mo")
        try:
            seen = pd.to_datetime(r["last_seen"], errors="coerce", utc=True)
            if pd.notna(seen) and (now - seen.tz_localize(None)).days > 14:
                fl.append("not seen for 14+ days (may be stale)")
        except Exception:      # noqa: BLE001
            pass
        if r.get("tracked_in"):
            fl.append(f"already in tracker ({r['tracked_in']})")
        reasons.append("; ".join(rs) if rs else "meets filters")
        flags.append("; ".join(fl))
    d["reasons"], d["flags"] = reasons, flags
    return d.sort_values("deal_score", ascending=False).reset_index(drop=True)
