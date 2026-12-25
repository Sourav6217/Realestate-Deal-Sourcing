"""Tiny SQLite store for search history (so results can be reloaded without spending API requests)."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

import pandas as pd

from .models import Criteria


def _db_path() -> Path:
    base = Path(__file__).resolve().parents[1] / "data"
    try:
        base.mkdir(exist_ok=True)
        test = base / ".write_test"
        test.write_text("x")
        test.unlink()
        return base / "agent_history.db"
    except OSError:
        return Path(tempfile.gettempdir()) / "agent_history.db"


def _conn(path: Path | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(str(path or _db_path()))
    con.execute("""CREATE TABLE IF NOT EXISTS searches (
        id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, criteria_hash TEXT, query_text TEXT, criteria_json TEXT,
        source TEXT, n_raw INTEGER, n_kept INTEGER, meta_json TEXT, results_json TEXT)""")
    return con


def criteria_hash(c: Criteria) -> str:
    d = c.to_dict()
    d.pop("text", None)
    return hashlib.md5(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _read_results(raw: str) -> pd.DataFrame:
    import io
    df = pd.read_json(io.StringIO(raw), orient="records", dtype={"listing_id": str, "zip": str, "mls_number": str})
    for col in ["reasons", "flags", "description", "agent_name", "agent_phone", "agent_email", "office_name", "url", "property_type",
                "tracked_in", "listing_type", "address", "city", "state", "source"]:
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str)
    return df


def save_search(c: Criteria, source: str, n_raw: int, results: pd.DataFrame, meta: dict, path: Path | None = None) -> int:
    with _conn(path) as con:
        cur = con.execute(
            "INSERT INTO searches (created_at, criteria_hash, query_text, criteria_json, source, n_raw, n_kept, meta_json, results_json) VALUES (?,?,?,?,?,?,?,?,?)",
            (datetime.now().strftime("%Y-%m-%d %H:%M"), criteria_hash(c), c.text, json.dumps(c.to_dict(), default=str), source, n_raw, len(results),
             json.dumps(meta, default=str), results.to_json(orient="records", date_format="iso")))
        return int(cur.lastrowid)


def list_searches(limit: int = 50, path: Path | None = None) -> pd.DataFrame:
    with _conn(path) as con:
        return pd.read_sql_query("SELECT id, created_at, query_text, source, n_raw, n_kept FROM searches ORDER BY id DESC LIMIT ?", con, params=(limit,))


def load_search(search_id: int, path: Path | None = None) -> tuple[Criteria, pd.DataFrame, dict]:
    with _conn(path) as con:
        row = con.execute("SELECT criteria_json, results_json, meta_json FROM searches WHERE id=?", (search_id,)).fetchone()
    if not row:
        raise KeyError(search_id)
    df = _read_results(row[1])
    return Criteria.from_dict(json.loads(row[0])), df, json.loads(row[2])


def previous_ids(c: Criteria, path: Path | None = None) -> set[str]:
    """Listing ids seen in the most recent earlier search with identical criteria (to flag NEW listings)."""
    with _conn(path) as con:
        row = con.execute("SELECT results_json FROM searches WHERE criteria_hash=? ORDER BY id DESC LIMIT 1", (criteria_hash(c),)).fetchone()
    if not row:
        return set()
    prev = _read_results(row[0])
    return set(prev["listing_id"].astype(str)) if "listing_id" in prev else set()


def delete_search(search_id: int, path: Path | None = None):
    with _conn(path) as con:
        con.execute("DELETE FROM searches WHERE id=?", (search_id,))
