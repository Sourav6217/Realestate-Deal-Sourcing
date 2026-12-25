"""Summit Dev Deal Sourcing Agent (Streamlit).

Describe the deals you want in plain English -> the agent searches a licensed listing source, removes duplicates, screens, scores and
ranks the listings, and exports them to your Excel tracker.  ARV and rehab estimates are deliberately a separate, later stage.
"""
from __future__ import annotations

import io
import json
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import ui
from agent import excel_export, storage
from agent.demo_data import demo_listings
from agent.models import Criteria, PROPERTY_TYPES, STRATEGIES, locations_to_text, text_to_locations
from agent.normalize import normalize_upload, verification_links
from agent.outreach import agent_email
from agent.parser import parse_rules, parse_with_llm
from agent.pipeline import narrative, run_pipeline
from agent.presets import CITY_CENTERS, PRESETS
from agent.providers import ProviderError, estimate_requests, search_rentcast
from agent.scoring import Weights
from agent.screening import load_tracker_keys

APP_DIR = Path(__file__).parent
st.set_page_config(page_title="Deal Sourcing Agent", page_icon="🏘️", layout="wide", initial_sidebar_state="expanded")
ui.inject_css()

SRC_API, SRC_UPLOAD, SRC_DEMO = "RentCast API (live listings)", "Upload a listings file", "Demo data (synthetic)"
STRAT_KEYS = list(STRATEGIES)


def secret(name: str, default: str = "") -> str:
    try:
        v = st.secrets.get(name)
    except Exception:  # noqa: BLE001  (no secrets file)
        v = None
    return str(v or os.environ.get(name, default) or "")


# ------------------------------------------------------------------ optional password gate (the app can spend paid API credits)
if secret("APP_PASSWORD") and not st.session_state.get("authed"):
    ui.hero("Deal Sourcing Agent", "Private tool: enter the team password.")
    pw = st.text_input("Password", type="password", key="pw_input")
    if st.button("Enter", key="btn_login"):
        if pw == secret("APP_PASSWORD"):
            st.session_state["authed"] = True
            st.rerun()
        else:
            st.error("Wrong password.")
    st.stop()

# ------------------------------------------------------------------ defaults
CRIT_DEFAULTS = dict(
    request_text="", c_strategy="fix_and_flip", c_locs="Baltimore, MD", c_max_price=250000.0, c_min_price=0.0, c_min_beds=0.0, c_min_baths=0.0,
    c_min_sqft=0, c_types=[], c_prefer_distressed=True, c_keywords="", c_min_dom=0, c_max_dom=0, c_exclude_hoa=False, c_min_year=0, c_max_year=0,
    w_value=35, w_motivation=25, w_distress=20, w_fit=20, max_pages=3, prefilter=True, restrict_loc=False, source=SRC_DEMO,
    llm_on=False)
for k, v in CRIT_DEFAULTS.items():
    st.session_state.setdefault(k, v)
st.session_state.setdefault("run", None)
st.session_state.setdefault("interp", None)


def set_criteria(c: Criteria):
    st.session_state.update(
        c_strategy=c.strategy, c_locs=locations_to_text(c.locations), c_max_price=float(c.max_price or 0), c_min_price=float(c.min_price or 0),
        c_min_beds=float(c.min_beds or 0), c_min_baths=float(c.min_baths or 0), c_min_sqft=int(c.min_sqft or 0), c_types=list(c.property_types),
        c_prefer_distressed=bool(c.prefer_distressed), c_keywords=", ".join(c.keywords), c_min_dom=int(c.min_dom or 0), c_max_dom=int(c.max_dom or 0),
        c_exclude_hoa=bool(c.exclude_hoa), c_min_year=int(c.min_year_built or 0), c_max_year=int(c.max_year_built or 0))


def criteria_from_state() -> Criteria:
    s = st.session_state
    nz = lambda v: (float(v) if v else None)  # noqa: E731
    return Criteria(
        strategy=s.c_strategy, locations=text_to_locations(s.c_locs), max_price=nz(s.c_max_price), min_price=nz(s.c_min_price),
        min_beds=nz(s.c_min_beds), min_baths=nz(s.c_min_baths), min_sqft=nz(s.c_min_sqft), property_types=list(s.c_types),
        min_year_built=int(s.c_min_year) or None, max_year_built=int(s.c_max_year) or None, min_dom=int(s.c_min_dom) or None,
        max_dom=int(s.c_max_dom) or None, prefer_distressed=bool(s.c_prefer_distressed),
        keywords=[k.strip() for k in s.c_keywords.split(",") if k.strip()], exclude_hoa=bool(s.c_exclude_hoa), text=s.request_text)


def interpret_cb():
    text = st.session_state.request_text
    res, note = None, ""
    key_a, key_o = secret("ANTHROPIC_API_KEY"), secret("OPENAI_API_KEY")
    if st.session_state.llm_on and (key_a or key_o) and text.strip():
        try:
            res = parse_with_llm(text, "anthropic" if key_a else "openai", key_a or key_o, secret("LLM_MODEL") or None)
        except Exception as exc:  # noqa: BLE001
            note = f"AI parsing failed ({type(exc).__name__}); used the built-in parser instead."
    if res is None:
        res = parse_rules(text)
    set_criteria(res.criteria)
    st.session_state["interp"] = {"items": res.interpretations, "warnings": res.warnings + ([note] if note else []), "method": res.method}


def apply_preset(name: str):
    c = PRESETS[name]
    st.session_state["request_text"] = c.text
    set_criteria(c)
    st.session_state["interp"] = {"items": [("preset", name, "")], "warnings": [], "method": "preset"}


# ------------------------------------------------------------------ cached data access
_API_CALLS = {"n": 0}


@st.cache_data(ttl=3600, show_spinner=False)
def cached_rentcast(fetch_json: str, api_key: str, max_pages: int, prefilter: bool):
    _API_CALLS["n"] += 1
    df, meta = search_rentcast(Criteria.from_dict(json.loads(fetch_json)), api_key, max_pages=max_pages, price_prefilter=prefilter)
    return df, asdict(meta)


@st.cache_data(show_spinner=False)
def parse_listing_file(name: str, content: bytes, sheet: str | None):
    if name.lower().endswith((".xlsx", ".xls")):
        raw = pd.read_excel(io.BytesIO(content), sheet_name=sheet or 0, header=None)
        header_row = 0
        for i in range(min(15, len(raw))):
            if any(str(v).strip().lower() == "address" for v in raw.iloc[i].tolist()):
                header_row = i
                break
        raw = pd.read_excel(io.BytesIO(content), sheet_name=sheet or 0, header=header_row)
    else:
        raw = pd.read_csv(io.BytesIO(content))
    return normalize_upload(raw, "Uploaded file")


@st.cache_data(show_spinner=False)
def parse_tracker(content: bytes):
    return load_tracker_keys(content)


def fetch_criteria(c: Criteria) -> Criteria:
    """Only the fields that change what the API returns (so tweaking beds/baths never re-spends requests)."""
    return Criteria(locations=c.locations, property_types=c.property_types, min_price=c.min_price, max_price=c.max_price, status=c.status)


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.markdown("### 🏘️ Deal Sourcing Agent")
    st.caption("Find, screen and rank listings. ARV and rehab come later in the ARV engine.")
    st.radio("Listing source", [SRC_DEMO, SRC_API, SRC_UPLOAD], key="source")
    api_key = ""
    if st.session_state.source == SRC_API:
        api_key = secret("RENTCAST_API_KEY")
        if api_key:
            st.success("RentCast key loaded from secrets.", icon="🔑")
        else:
            api_key = st.text_input("RentCast API key", type="password", key="api_key_input", help="Or add RENTCAST_API_KEY to the app secrets.")
        st.slider("Max pages per location (500 listings each)", 1, 6, key="max_pages")
        st.checkbox("Pre-filter price at the API (saves pages)", key="prefilter")
    elif st.session_state.source == SRC_DEMO:
        st.warning("Synthetic demo listings: not real properties. Switch to the API or upload a file for real work.", icon="🧪")
    st.divider()
    st.markdown("**Optional inputs**")
    tracker_file = st.file_uploader("Your tracker workbook (to flag listings you already track)", type=["xlsx"], key="tracker_up")
    template_file = st.file_uploader("Excel template to fill on export", type=["xlsx"], key="template_up",
                                     help="Your Baltimore / Houston / NY / California deal-sourcing sheet. New rows are appended with formatting kept.")
    if secret("ANTHROPIC_API_KEY") or secret("OPENAI_API_KEY"):
        st.checkbox("Use AI to interpret requests", key="llm_on", help="Falls back to the built-in parser if the AI call fails.")
    with st.expander("Scoring weights"):
        st.caption("Relative importance (normalised). Value = discount vs area $/sqft; Motivation = days on market & price cuts; "
                   "Distress = foreclosure/short sale, remarks, age; Fit = price headroom and extra beds/baths.")
        st.slider("Value", 0, 60, key="w_value")
        st.slider("Motivation", 0, 60, key="w_motivation")
        st.slider("Distress", 0, 60, key="w_distress")
        st.slider("Fit", 0, 60, key="w_fit")
    st.caption("Listings can be outdated or under contract. Always verify at the source.")

weights = Weights(st.session_state.w_value, st.session_state.w_motivation, st.session_state.w_distress, st.session_state.w_fit)

# ------------------------------------------------------------------ step 1: request
ui.hero("Deal Sourcing Agent", "Describe the deals you want. The agent finds, screens and ranks them, then fills your Excel tracker.")
st.markdown('<div class="stepper">Step 1 · Describe what you want</div>', unsafe_allow_html=True)
st.text_area("Your request", key="request_text", height=90,
             placeholder="e.g. Find fix-and-flip homes in Baltimore, Maryland under $250,000 with at least 3 bedrooms and 2 bathrooms. Distressed or renovation-needed preferred.")
b1, b2 = st.columns([1, 4])
b1.button("🔍 Interpret request", on_click=interpret_cb, type="primary", key="btn_interpret")
with b2:
    st.caption("Or start from a Summit Dev buy box:")
pcols = st.columns(len(PRESETS))
for col, name in zip(pcols, PRESETS):
    col.button(name, on_click=apply_preset, args=(name,), key=f"preset_{name}")

interp = st.session_state.get("interp")
if interp:
    ui.chips([(f, v) for f, v, _ in interp["items"]] or [("note", "nothing recognised yet")])
    for w in interp["warnings"]:
        st.warning(w, icon="⚠️")

with st.expander("✏️ Review and edit the search filters", expanded=True):
    r1 = st.columns([1.2, 1.4, 1, 1])
    r1[0].selectbox("Strategy", STRAT_KEYS, format_func=lambda k: STRATEGIES[k], key="c_strategy")
    r1[1].text_area("Locations (one per line: City, ST or ZIP)", key="c_locs", height=96)
    r1[2].number_input("Max price ($, 0 = none)", 0.0, 20_000_000.0, step=5000.0, key="c_max_price")
    r1[3].number_input("Min price ($)", 0.0, 20_000_000.0, step=5000.0, key="c_min_price")
    r2 = st.columns(5)
    r2[0].number_input("Min bedrooms", 0.0, 10.0, step=1.0, key="c_min_beds")
    r2[1].number_input("Min bathrooms", 0.0, 10.0, step=0.5, key="c_min_baths")
    r2[2].number_input("Min sq ft", 0, 10000, step=100, key="c_min_sqft")
    r2[3].number_input("Min days on market", 0, 365, step=5, key="c_min_dom")
    r2[4].number_input("Max days on market (0 = none)", 0, 365, step=5, key="c_max_dom")
    r3 = st.columns([2, 1, 1, 1.5, 1])
    r3[0].multiselect("Property types (empty = any)", PROPERTY_TYPES, key="c_types")
    r3[1].number_input("Built after (year)", 0, 2026, step=5, key="c_min_year")
    r3[2].number_input("Built before (year)", 0, 2026, step=5, key="c_max_year")
    r3[3].text_input("Extra distress keywords (comma separated)", key="c_keywords")
    with r3[4]:
        st.checkbox("Prefer distressed", key="c_prefer_distressed")
        st.checkbox("Exclude HOA", key="c_exclude_hoa")
    if st.session_state.source == SRC_UPLOAD:
        st.checkbox("Only keep listings inside the locations above", key="restrict_loc")

criteria = criteria_from_state()

# ------------------------------------------------------------------ step 2: run
st.markdown('<div class="stepper">Step 2 · Run the search</div>', unsafe_allow_html=True)
raw_upload, upload_report = None, None
if st.session_state.source == SRC_UPLOAD:
    up = st.file_uploader("Listings file (CSV or Excel: MLS export, tracker, etc.)", type=["csv", "xlsx", "xls"], key="listing_up")
    st.download_button("⬇ Listings template", (APP_DIR / "data" / "listings_template.csv").read_bytes(), "listings_template.csv", "text/csv", key="dl_tpl")
    if up is not None:
        sheet = None
        if up.name.lower().endswith((".xlsx", ".xls")):
            names = pd.ExcelFile(io.BytesIO(up.getvalue())).sheet_names
            sheet = st.selectbox("Sheet", names, key="sheet_pick") if len(names) > 1 else names[0]
        try:
            raw_upload, upload_report = parse_listing_file(up.name, up.getvalue(), sheet)
            st.caption(f"Read {upload_report['rows_out']} rows. Recognised columns: {', '.join(upload_report['mapped_columns'].values())}.")
        except Exception as exc:  # noqa: BLE001
            st.error(f"Could not read the file: {exc}")

rc1, rc2 = st.columns([1, 3])
run_clicked = rc1.button("▶ Run search", type="primary", key="btn_run")
with rc2:
    if st.session_state.source == SRC_API:
        lo, hi = estimate_requests(criteria, int(st.session_state.max_pages))
        st.caption(f"Uses about {lo}–{hi} RentCast requests (the free plan includes 50 per month). Identical searches are cached for one hour.")
    else:
        st.caption(f"{len(criteria.locations)} location(s) · max price {ui.money(criteria.max_price) if criteria.max_price else 'none'} · "
                   f"{STRATEGIES[criteria.strategy]}")

if run_clicked:
    meta = {"source": st.session_state.source, "notes": [], "errors": [], "requests_used": 0}
    raw = None
    try:
        if not criteria.locations and st.session_state.source != SRC_UPLOAD:
            raise ProviderError("Add at least one location.")
        if st.session_state.source == SRC_DEMO:
            raw = demo_listings(criteria)
        elif st.session_state.source == SRC_API:
            before = _API_CALLS["n"]
            raw, m = cached_rentcast(json.dumps(fetch_criteria(criteria).to_dict(), sort_keys=True), api_key, int(st.session_state.max_pages), bool(st.session_state.prefilter))
            meta.update(m)
            meta["source"] = "RentCast API"
            if _API_CALLS["n"] == before:
                meta["notes"] = list(meta.get("notes", [])) + ["Served from cache (no API requests used)."]
                meta["requests_used"] = 0
        else:
            if raw_upload is None:
                raise ProviderError("Upload a listings file first.")
            raw = raw_upload
            meta["source"] = "Uploaded file"
    except ProviderError as exc:
        st.error(str(exc))
    except Exception as exc:  # noqa: BLE001
        st.error(f"Search failed: {type(exc).__name__}: {exc}")
    if raw is not None:
        tracker_keys = parse_tracker(tracker_file.getvalue()) if tracker_file is not None else None
        prev = storage.previous_ids(criteria)
        result = run_pipeline(raw, criteria, weights, tracker_keys, bool(st.session_state.restrict_loc), prev)
        meta["retrieved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        meta.update({"n_raw": result["counts"]["raw"], "n_duplicates": result["counts"]["duplicates"], "n_rejected": result["counts"]["rejected"]})
        sid = storage.save_search(criteria, meta["source"], result["counts"]["raw"], result["listings"], meta)
        st.session_state["run"] = {"id": sid, "criteria": criteria.to_dict(), "result": result, "meta": meta, "stamp": datetime.now().timestamp()}
        st.session_state.pop("shortlist_all", None)

# ------------------------------------------------------------------ results
run = st.session_state.get("run")
tab_res, tab_map, tab_rej, tab_det, tab_hist, tab_help = st.tabs(["📋 Results & shortlist", "🗺 Map", "🚫 Screened out", "ℹ️ Search details", "🕘 History", "📖 Help & deploy"])

if run is None:
    with tab_res:
        st.info("Interpret a request (or pick a buy box above), review the filters, then press **Run search**. "
                "Start with the demo data to see how it works, then switch the listing source to the RentCast API.")
else:
    result, meta = run["result"], run["meta"]
    rc = Criteria.from_dict(run["criteria"])
    df = result["listings"].copy()
    counts = result["counts"]
    with tab_res:
        st.markdown('<div class="stepper">Step 3 · Review, shortlist and export</div>', unsafe_allow_html=True)
        k = st.columns(5)
        with k[0]:
            ui.kpi("Retrieved", f"{counts['raw']:,}", meta.get("source", ""))
        with k[1]:
            ui.kpi("Duplicates removed", f"{counts['duplicates']}", f"{counts['unique']} unique")
        with k[2]:
            ui.kpi("Screened out", f"{counts['rejected']}", "missed your filters", "amber" if counts["rejected"] else "neutral")
        with k[3]:
            ui.kpi("Matching listings", f"{counts['kept']}", f"{counts['new']} new" if counts["new"] and counts["new"] < counts["kept"] else "", "blue")
        with k[4]:
            ui.kpi("Tier A (score ≥ 70)", f"{counts['tier_a']}", "", "green" if counts["tier_a"] else "neutral")
        st.write("")
        st.markdown(narrative(result, rc))
        if df.empty:
            st.info("No listings to show for this search. Loosen the filters (price, bedrooms, property types) and run again.")
        else:

            f1, f2, f3, f4 = st.columns([1.2, 1.2, 1.4, 1])
            tiers = f1.multiselect("Tiers", ["A", "B", "C"], default=["A", "B", "C"], key="f_tiers")
            min_score = f2.slider("Min score", 0, 100, 0, key="f_score")
            text = f3.text_input("Search address / city / agent", key="f_text")
            only_new = f4.checkbox("New only", key="f_new") if counts["new"] and counts["new"] < counts["kept"] else False
            view = df[df["tier"].isin(tiers) & (df["deal_score"] >= min_score)]
            if text.strip():
                t = text.strip().lower()
                view = view[view.apply(lambda r: t in f"{r['address']} {r['city']} {r['agent_name']} {r['zip']}".lower(), axis=1)]
            if only_new:
                view = view[view["is_new"]]
            sel_default = st.session_state.get("shortlist_all", False)
            s1, s2, s3 = st.columns([1, 1, 4])
            if s1.button("Select all tier A", key="btn_selA"):
                st.session_state["shortlist_all"] = "A"
                st.rerun()
            if s2.button("Clear selection", key="btn_clr"):
                st.session_state["shortlist_all"] = "none"
                st.rerun()
            mode = st.session_state.get("shortlist_all")
            tbl = pd.DataFrame({
                "Shortlist": (view["tier"] == "A").to_numpy() if mode == "A" else np.zeros(len(view), bool),
                "Tier": view["tier"], "Score": view["deal_score"], "Address": view["address"], "City": view["city"], "ZIP": view["zip"],
                "Type": view["property_type"], "Price": view["price"], "Beds": view["beds"], "Baths": view["baths"], "Sqft": view["sqft"],
                "Built": view["year_built"], "DOM": view["days_on_market"], "Cuts": view["price_drops"], "$/sqft": view["ppsf"].round(0),
                "vs area": (view["discount_pct"] * 100).round(0), "Why it ranks": view["reasons"], "Check": view["flags"],
                "Agent": view["agent_name"], "Verify": [verification_links(r)["Zillow"] for _, r in view.iterrows()], "id": view["listing_id"].to_numpy()})
            ed = ui.editor(tbl, key=f"res_editor_{run['stamp']}_{mode}_{len(view)}", hide_index=True, disabled=[c for c in tbl.columns if c != "Shortlist"],
                           column_order=[c for c in tbl.columns if c != "id"],
                           column_config={
                               "Shortlist": st.column_config.CheckboxColumn("✔", help="Include in the export"),
                               "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
                               "Price": st.column_config.NumberColumn(format="dollar" if ui.NEW_API else "$%d"),
                               "$/sqft": st.column_config.NumberColumn(format="%d"), "vs area": st.column_config.NumberColumn(format="%+d%%"),
                               "Why it ranks": st.column_config.TextColumn(width="large"), "Check": st.column_config.TextColumn(width="medium"),
                               "Verify": st.column_config.LinkColumn("Verify", display_text="Zillow ↗")})
            picked = set(ed.loc[ed["Shortlist"], "id"])
            st.caption(f"{len(view)} shown · {len(picked)} shortlisted. 'vs area' compares asking $/sqft with the local median of the retrieved listings; it is not an ARV.")

            st.markdown("#### Property detail")
            if len(view):
                choice = st.selectbox("Open a property", view.index, format_func=lambda i: f"{view.loc[i, 'address']}, {view.loc[i, 'city']} · ${view.loc[i, 'price']:,.0f} · score {int(view.loc[i, 'deal_score'])}", key="detail_pick")
                r = view.loc[choice]
                d1, d2, d3 = st.columns([1.2, 1, 1.2])
                with d1:
                    st.markdown(f"**{r['address']}, {r['city']}, {r['state']} {r['zip']}**")
                    ui.chips([("Price", ui.money(r["price"])), ("Beds/Baths", f"{r['beds']:g}/{r['baths']:g}" if pd.notna(r["beds"]) else "n/a"),
                              ("Sqft", f"{r['sqft']:,.0f}" if pd.notna(r["sqft"]) else "n/a"), ("Built", f"{r['year_built']:.0f}" if pd.notna(r["year_built"]) else "n/a"),
                              ("DOM", f"{r['days_on_market']:.0f}" if pd.notna(r["days_on_market"]) else "n/a"), ("Type", r["property_type"] or "n/a")])
                    st.write(f"**Why it ranks:** {r['reasons']}")
                    if r["flags"]:
                        st.warning(r["flags"], icon="⚠️")
                    if r["description"]:
                        st.caption(r["description"][:400])
                    links = verification_links(r)
                    st.markdown(" · ".join(f"[{n}]({u})" for n, u in links.items()) + (f" · [Listing]({r['url']})" if r["url"] else ""))
                with d2:
                    st.markdown("**Score breakdown**")
                    for n, col in (("Value", "score_value"), ("Motivation", "score_motivation"), ("Distress", "score_distress"), ("Fit", "score_fit")):
                        ui.score_bar(n, float(r[col]))
                    st.markdown(f"**Overall {int(r['deal_score'])}/100 · Tier {r['tier']}**")
                    st.caption(f"Data completeness {r['completeness']:.0%}")
                with d3:
                    st.markdown("**Listing agent**")
                    st.write(f"{r['agent_name'] or 'n/a'} · {r['office_name'] or ''}\n\n{r['agent_phone'] or ''} {r['agent_email'] or ''}")
                    subj, body = agent_email(r)
                    st.text_area("Draft email (review before sending)", f"Subject: {subj}\n\n{body}", height=210, key=f"mail_{choice}")

            st.markdown("#### Export")
            export_df = df[df["listing_id"].isin(picked)] if picked else df[df["tier"].isin(["A", "B"])]
            st.caption(f"Exporting **{len(export_df)}** listings ({'your shortlist' if picked else 'all tier A and B, since nothing is shortlisted'}).")
            e1, e2, e3, e4 = st.columns(4)
            if template_file is not None:
                try:
                    xl, rep = excel_export.export_to_template(template_file.getvalue(), export_df)
                    e1.download_button("⬇ Fill my Excel template", xl, f"{Path(template_file.name).stem}_updated.xlsx",
                                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="dl_tpl_fill", type="primary")
                    st.caption(f"Template: appended {rep['rows_written']} rows to '{rep['sheet']}' from row {rep['first_row']}. ARV / comps columns left blank for the next stage.")
                except Exception as exc:  # noqa: BLE001
                    e1.error(f"Template error: {exc}")
            else:
                e1.caption("Upload your Excel template in the sidebar to fill it directly.")
            wb = excel_export.build_report_workbook(df, picked, result["rejected"], result["removed"], rc, meta)
            e2.download_button("⬇ Report workbook", wb, f"deal_sourcing_{datetime.now():%Y%m%d_%H%M}.xlsx",
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="dl_report")
            e3.download_button("⬇ Listings (CSV)", export_df.to_csv(index=False).encode(), "listings.csv", "text/csv", key="dl_csv")
            e4.download_button("⬇ Agent outreach list (CSV)", excel_export.agents_csv(export_df), "agents.csv", "text/csv", key="dl_agents")

    with tab_map:
        m = df.copy()
        miss = m["latitude"].isna() | m["longitude"].isna()
        if miss.any():
            for i in m.index[miss]:
                cen = CITY_CENTERS.get((str(m.loc[i, "city"]).lower(), m.loc[i, "state"]))
                if cen:
                    m.loc[i, "latitude"], m.loc[i, "longitude"] = cen
        m = m.dropna(subset=["latitude", "longitude"])
        if m.empty:
            st.info("No coordinates available for these listings.")
        else:
            fig = go.Figure()
            for tier, color in (("C", "#8A94A6"), ("B", "#F2A900"), ("A", "#2E9E5B")):
                s = m[m["tier"] == tier]
                if s.empty:
                    continue
                fig.add_trace(go.Scattermap(lat=s["latitude"], lon=s["longitude"], mode="markers", name=f"Tier {tier}",
                                            marker=dict(size=9 + s["deal_score"] / 10, color=color, opacity=0.85),
                                            text=s["address"] + ", " + s["city"] + "<br>$" + s["price"].map("{:,.0f}".format) + " · score " + s["deal_score"].astype(int).astype(str),
                                            hoverinfo="text"))
            fig.update_layout(map=dict(style="open-street-map", center=dict(lat=float(m["latitude"].mean()), lon=float(m["longitude"].mean())), zoom=9),
                              height=560, margin=dict(l=0, r=0, t=0, b=0), legend=dict(orientation="h", y=1.02, x=0))
            ui.show_chart(fig, key="deal_map")

    with tab_rej:
        rj = result["rejected"]
        if rj.empty:
            st.info("Nothing was screened out.")
        else:
            vc = rj["reject_reason"].value_counts().reset_index()
            vc.columns = ["Reason", "Listings"]
            c1, c2 = st.columns([1, 2])
            with c1:
                ui.show_df(vc, hide_index=True)
            with c2:
                ui.show_df(rj[[c for c in ["address", "city", "zip", "price", "beds", "baths", "sqft", "property_type", "reject_reason"] if c in rj]], hide_index=True)
        if not result["removed"].empty:
            st.markdown(f"**{len(result['removed'])} duplicate listing(s) removed**")
            ui.show_df(result["removed"][[c for c in ["address", "city", "zip", "price", "source", "mls_number", "duplicate_of"] if c in result["removed"]]], hide_index=True)

    with tab_det:
        st.markdown("**Criteria used**")
        st.json(run["criteria"], expanded=False)
        ui.chips([("Source", meta.get("source", "")), ("Retrieved", meta.get("retrieved_at", "")), ("API requests used", meta.get("requests_used", 0))])
        for n in meta.get("notes", []):
            st.info(n)
        for e in meta.get("errors", []):
            st.error(e)
        if meta.get("per_location"):
            ui.show_df(pd.DataFrame(list(meta["per_location"].items()), columns=["Location", "Listings retrieved"]), hide_index=True)
        if meta.get("params_log"):
            with st.expander("API request parameters"):
                st.json(meta["params_log"][:20])
        st.markdown("**Data quality of the matching listings** (share of listings with each field)")
        fields = ["price", "beds", "baths", "sqft", "year_built", "days_on_market", "agent_name", "agent_email", "lot_sqft"]
        q = pd.DataFrame({"Field": fields, "Filled": [float(df[f].notna().mean() * 100) if len(df) else 0 for f in fields]})
        ui.show_df(q, hide_index=True, column_config={"Filled": st.column_config.ProgressColumn("Filled %", min_value=0, max_value=100, format="%d")})

with tab_hist:
    hist = storage.list_searches()
    if hist.empty:
        st.info("Your searches are saved here so you can reload them without spending API requests.")
    else:
        ui.show_df(hist, hide_index=True)
        h1, h2, h3 = st.columns([1, 1, 4])
        sid = h1.number_input("Search id", int(hist["id"].min()), int(hist["id"].max()), int(hist["id"].iloc[0]), key="hist_id")
        if h2.button("Load", key="btn_hist_load"):
            try:
                hc, hdf, hmeta = storage.load_search(int(sid))
                from agent.pipeline import run_pipeline as _rp  # noqa: F401
                counts = {"raw": int(len(hdf)), "duplicates": 0, "unique": int(len(hdf)), "rejected": 0, "kept": int(len(hdf)),
                          "tier_a": int((hdf["tier"] == "A").sum()) if "tier" in hdf else 0, "new": 0}
                if "is_new" not in hdf:
                    hdf["is_new"] = False
                st.session_state["run"] = {"id": int(sid), "criteria": hc.to_dict(), "stamp": datetime.now().timestamp(), "meta": hmeta,
                                           "result": {"listings": hdf, "rejected": pd.DataFrame(), "removed": pd.DataFrame(), "counts": counts}}
                set_criteria(hc)
                st.rerun()
            except KeyError:
                st.error("No search with that id.")
        if h3.button("Delete this search", key="btn_hist_del"):
            storage.delete_search(int(sid))
            st.rerun()
        st.caption("On Streamlit Community Cloud the history file is temporary and is cleared when the app restarts; download your exports.")

with tab_help:
    st.markdown("""
### How the agent works
1. **Interpret**: your sentence becomes editable filters (built-in parser; optional AI parsing if an Anthropic/OpenAI key is in the secrets).
2. **Search**: RentCast API (licensed data), an uploaded MLS/broker export, or demo data. Portals such as Zillow, Redfin and Realtor.com restrict automated access in their terms, so the app does **not** scrape them; use the *Verify* links to check a listing by hand.
3. **Clean**: duplicate listings are merged (most complete record kept) and listings already in your tracker are flagged.
4. **Screen**: hard filters (price, beds, baths, type, days on market, ...) with a reason for every listing screened out.
5. **Score (0-100)**: value (below local $/sqft), seller motivation (days on market, price cuts), distress (foreclosure/short sale, remarks, age) and fit. This is a *ranking aid*, **not an ARV**.
6. **Export**: fill your Excel tracker template, or download a report workbook, CSV and an agent outreach list.

### Deploy on Streamlit Community Cloud
1. Push this folder to a GitHub repository (the `app.py` at the root of the folder you deploy).
2. On share.streamlit.io choose **New app**, pick the repo, branch and `app.py`.
3. Open **Settings → Secrets** and paste:
```toml
RENTCAST_API_KEY = "your-key"
APP_PASSWORD = "choose-a-team-password"
# optional AI request parsing
# ANTHROPIC_API_KEY = "..."
# OPENAI_API_KEY = "..."
```
4. Deploy. Keep secrets out of GitHub.

### Limits to keep in mind
- RentCast listings can lag by 12-24 hours, and may not include remarks or listing URLs; use the Verify links.
- Free RentCast plan: 50 requests per month. The app shows how many a search can use and caches identical searches for an hour.
- Scores use listing data only. Verify ARV, rehab and zoning before acting (the next stage).
""")
