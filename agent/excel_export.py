"""Excel outputs: fill the team's own tracker template, or build a standalone report workbook."""
from __future__ import annotations

import io
from copy import copy
from datetime import date

import numpy as np
import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import Criteria, STRATEGIES
from .normalize import verification_links

HEADER_ALIASES = {
    "address": ["address", "street address"], "city": ["city"], "state": ["state"], "zip": ["zip code", "zip", "zipcode"],
    "url": ["link", "url", "listing link"], "sqft": ["sqft", "sq ft", "square feet"], "beds": ["beds", "bedrooms"], "baths": ["baths", "bathrooms"],
    "price": ["list price", "listing price", "price", "asking price"], "agent": ["listing agent", "agent"],
    "notes": ["my notes", "notes", "my note"], "year_built": ["year built"], "dom": ["days on market", "dom"],
    "mls": ["mls", "mls #", "mls number"], "ptype": ["property type", "type"],
}
SHEET_PREFERENCE = ["houses", "homes", "lots", "land"]
NAVY = PatternFill("solid", fgColor="1F3864")
WHITE_BOLD = Font(name="Arial", bold=True, color="FFFFFF", size=10)
BODY = Font(name="Arial", size=10)


def _find_header(ws, max_scan: int = 15):
    for r in range(1, min(ws.max_row, max_scan) + 1):
        vals = {}
        for c in ws[r]:
            if c.value is not None and str(c.value).strip():
                vals[str(c.value).strip().lower()] = c.column
        if "address" in vals:
            return r, vals
    return None, {}


def _pick_sheet(wb, hint: str | None):
    if hint:
        for ws in wb.worksheets:
            if ws.title.strip().lower() == hint.strip().lower() and _find_header(ws)[0]:
                return ws
    for pref in SHEET_PREFERENCE:
        for ws in wb.worksheets:
            if ws.title.strip().lower() == pref and _find_header(ws)[0]:
                return ws
    for ws in wb.worksheets:
        if "past" not in ws.title.lower() and _find_header(ws)[0]:
            return ws
    raise ValueError("No sheet with an 'Address' header row was found in the template.")


def note_text(r) -> str:
    bits = [f"Agent-sourced {date.today():%d %b %Y}", f"score {int(r['deal_score'])} ({r['tier']})" if "deal_score" in r and pd.notna(r["deal_score"]) else ""]
    if r.get("reasons"):
        bits.append(str(r["reasons"]))
    if pd.notna(r.get("days_on_market")):
        bits.append(f"DOM {int(r['days_on_market'])}")
    if pd.notna(r.get("year_built")):
        bits.append(f"built {int(r['year_built'])}")
    if r.get("mls_number"):
        bits.append(f"MLS {r['mls_number']}")
    if r.get("flags"):
        bits.append("check: " + str(r["flags"]))
    return " | ".join(b for b in bits if b)


def export_to_template(template_bytes: bytes, df: pd.DataFrame, sheet_hint: str | None = None) -> tuple[bytes, dict]:
    """Append listings to the team's sheet, preserving formatting.  Est ARV / comps columns are left blank for the ARV stage."""
    wb = load_workbook(io.BytesIO(template_bytes))
    ws = _pick_sheet(wb, sheet_hint)
    hdr_row, headers = _find_header(ws)
    colmap = {}
    for field, aliases in HEADER_ALIASES.items():
        for a in aliases:
            if a in headers:
                colmap[field] = headers[a]
                break
    addr_col = colmap["address"]
    last = hdr_row
    for r in range(hdr_row + 1, ws.max_row + 1):
        if ws.cell(row=r, column=addr_col).value not in (None, ""):
            last = r
    style_row = last if last > hdr_row else hdr_row + 1
    row = last + 1
    written = 0
    for _, rec in df.iterrows():
        for c in range(1, ws.max_column + 1):             # carry the formatting of the previous data row across the whole row
            src = ws.cell(row=style_row, column=c)
            dst = ws.cell(row=row, column=c)
            if src.has_style:
                dst._style = copy(src._style)
        links = verification_links(rec)
        values = {
            "address": rec["address"], "city": rec["city"], "state": rec["state"], "zip": rec["zip"], "sqft": rec["sqft"], "beds": rec["beds"],
            "baths": rec["baths"], "price": rec["price"], "year_built": rec["year_built"], "dom": rec["days_on_market"],
            "mls": rec["mls_number"], "ptype": rec["property_type"],
            "agent": " | ".join(x for x in [rec["agent_name"], rec["office_name"], rec["agent_phone"]] if x), "notes": note_text(rec),
        }
        for field, col in colmap.items():
            if field == "url":
                url = rec["url"] or links["Zillow"]
                cell = ws.cell(row=row, column=col, value=url)
                cell.hyperlink = url
                continue
            v = values.get(field)
            if v is None or (isinstance(v, float) and np.isnan(v)) or v == "":
                continue
            ws.cell(row=row, column=col, value=float(v) if isinstance(v, (np.floating, np.integer)) else v)
        row += 1
        written += 1
    out = io.BytesIO()
    wb.save(out)
    unmapped = [h for h in headers if h not in sum(HEADER_ALIASES.values(), [])]
    return out.getvalue(), {"sheet": ws.title, "rows_written": written, "first_row": last + 1, "mapped": sorted(colmap),
                            "left_blank_for_next_stage": unmapped}


def _style_sheet(ws, widths: dict[str, int] | None = None):
    for cell in ws[1]:
        cell.fill, cell.font = NAVY, WHITE_BOLD
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = BODY
    for i, col in enumerate(ws.columns, 1):
        name = str(col[0].value or "")
        ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(name, min(40, max(11, len(name) + 3)))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


REPORT_COLS = ["tier", "deal_score", "address", "city", "state", "zip", "property_type", "price", "beds", "baths", "sqft", "year_built",
               "days_on_market", "price_drops", "price_drop_pct", "ppsf", "market_ppsf", "discount_pct", "listing_type", "reasons", "flags",
               "agent_name", "agent_phone", "agent_email", "office_name", "mls_number", "url", "source", "retrieved_at"]


def build_report_workbook(listings: pd.DataFrame, shortlist_ids: set, rejected: pd.DataFrame, removed: pd.DataFrame,
                          criteria: Criteria, meta: dict) -> bytes:
    cols = [c for c in REPORT_COLS if c in listings.columns]
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        tier_counts = listings["tier"].value_counts().to_dict() if "tier" in listings else {}
        summary = [
            ("Report date", f"{date.today():%d %b %Y}"), ("Request", criteria.text or "(set with filters)"),
            ("Strategy", STRATEGIES.get(criteria.strategy, criteria.strategy)), ("Locations", criteria.location_label()),
            ("Max price", criteria.max_price), ("Min price", criteria.min_price), ("Min beds / baths", f"{criteria.min_beds or '-'} / {criteria.min_baths or '-'}"),
            ("Listings retrieved", meta.get("n_raw")), ("Duplicates removed", meta.get("n_duplicates")), ("Screened out by filters", meta.get("n_rejected")),
            ("Listings matching all filters", len(listings)), ("Tier A / B / C", f"{tier_counts.get('A', 0)} / {tier_counts.get('B', 0)} / {tier_counts.get('C', 0)}"),
            ("Shortlisted by user", len(shortlist_ids)), ("Data source", meta.get("source")),
            ("Important", "Scores are preliminary and use listing data only. ARV, rehab costs and comps are NOT estimated here; review each property manually."),
        ]
        pd.DataFrame(summary, columns=["Item", "Value"]).to_excel(xw, sheet_name="Deal Summary", index=False)
        _style_sheet(xw.sheets["Deal Summary"], {"Item": 28, "Value": 90})
        lst = listings[cols].copy()
        lst.insert(0, "shortlisted", listings["listing_id"].isin(shortlist_ids).map({True: "Yes", False: ""}))
        lst.to_excel(xw, sheet_name="Property Listings", index=False)
        ws = xw.sheets["Property Listings"]
        _style_sheet(ws, {"reasons": 55, "flags": 40, "address": 28, "url": 40})
        for row in ws.iter_rows(min_row=2):
            for cell, name in zip(row, ["shortlisted"] + cols):
                if name in ("price", "market_ppsf", "ppsf"):
                    cell.number_format = '$#,##0'
                elif name in ("price_drop_pct", "discount_pct"):
                    cell.number_format = '0.0%'
        if not rejected.empty:
            rj = rejected[[c for c in ["address", "city", "state", "zip", "price", "beds", "baths", "sqft", "property_type", "reject_reason"] if c in rejected]]
            rj.to_excel(xw, sheet_name="Screened Out", index=False)
            _style_sheet(xw.sheets["Screened Out"], {"reject_reason": 40, "address": 28})
        if not removed.empty:
            rm = removed[[c for c in ["address", "city", "zip", "price", "source", "mls_number", "duplicate_of"] if c in removed]]
            rm.to_excel(xw, sheet_name="Duplicates Removed", index=False)
            _style_sheet(xw.sheets["Duplicates Removed"], {"address": 28, "duplicate_of": 28})
        src = [("Source", meta.get("source")), ("API requests used", meta.get("requests_used")), ("Retrieved at", meta.get("retrieved_at")),
               ("Notes", "; ".join(meta.get("notes", [])) or "-"), ("Errors", "; ".join(meta.get("errors", [])) or "-"),
               ("Scoring", "Value (below local median $/sqft), motivation (days on market, price cuts), distress (listing type, remarks, age), fit (price headroom, beds/baths). Weights set in the app."),
               ("Listing accuracy", "Listings can be outdated, withdrawn or under contract. Verify each one at its source before acting.")]
        pd.DataFrame(src, columns=["Item", "Value"]).to_excel(xw, sheet_name="Assumptions & Sources", index=False)
        _style_sheet(xw.sheets["Assumptions & Sources"], {"Item": 26, "Value": 110})
    return buf.getvalue()


def agents_csv(df: pd.DataFrame) -> bytes:
    """Outreach list: one row per listing agent with the addresses they hold (feeds the agent outreach tracker)."""
    d = df[df["agent_name"].astype(str).str.len() > 0].copy()
    if d.empty:
        return pd.DataFrame(columns=["Name", "Firm", "Email", "Phone", "Market", "Listings"]).to_csv(index=False).encode()
    g = d.groupby(["agent_name", "office_name", "agent_email", "agent_phone"], dropna=False).agg(
        Market=("city", lambda s: ", ".join(sorted(set(s)))), Listings=("address", lambda s: "; ".join(s))).reset_index()
    g.columns = ["Name", "Firm", "Email", "Phone", "Market", "Listings"]
    return g.to_csv(index=False).encode()
