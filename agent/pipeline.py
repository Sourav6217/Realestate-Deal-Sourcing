"""End-to-end screening pipeline (pure pandas; used by the app and by tests)."""
from __future__ import annotations

import pandas as pd

from .models import Criteria
from .scoring import Weights, score_listings
from .screening import apply_filters, dedupe, mark_tracked


def run_pipeline(raw: pd.DataFrame, criteria: Criteria, weights: Weights | None = None, tracker_keys: dict | None = None,
                 restrict_locations: bool = False, previous_ids: set | None = None) -> dict:
    unique, removed = dedupe(raw)
    kept, rejected = apply_filters(unique, criteria, restrict_locations)
    kept = mark_tracked(kept, tracker_keys) if tracker_keys else kept.assign(tracked_in="")
    scored = score_listings(kept, unique, criteria, weights)
    if len(scored):
        scored["is_new"] = (~scored["listing_id"].astype(str).isin(previous_ids)) if previous_ids else False
    else:
        scored["is_new"] = []
    return {"listings": scored, "rejected": rejected, "removed": removed,
            "counts": {"raw": int(len(raw)), "duplicates": int(len(removed)), "unique": int(len(unique)), "rejected": int(len(rejected)),
                       "kept": int(len(scored)), "tier_a": int((scored["tier"] == "A").sum()) if len(scored) else 0,
                       "new": int(scored["is_new"].sum()) if len(scored) else 0}}


def narrative(result: dict, criteria: Criteria) -> str:
    c, df = result["counts"], result["listings"]
    if df.empty:
        return (f"No listings matched. {c['raw']} were retrieved, {c['rejected']} failed the filters. "
                "Try raising the price cap, lowering bedroom/bath minimums or adding more locations.")
    top = df.head(3)
    names = ", ".join(f"{r['address']} ({r['city']}, ${r['price']:,.0f}, score {int(r['deal_score'])})" for _, r in top.iterrows())
    s = (f"Retrieved {c['raw']} listings, removed {c['duplicates']} duplicates and screened out {c['rejected']} that missed your filters, "
         f"leaving {c['kept']} candidates ({c['tier_a']} in tier A). Top picks: {names}.")
    if c["new"] and c["new"] < c["kept"]:
        s += f" {c['new']} are new since the last identical search."
    return s
