"""Streamlit presentation helpers."""
from __future__ import annotations

import html

import pandas as pd
import streamlit as st

TONES = {
    "neutral": ("#F3F6FB", "#1F3864", "#D5DDEC"), "green": ("#EAF7EF", "#1E7A44", "#BFE3CC"), "amber": ("#FFF6E0", "#9A6A00", "#F5DFA3"),
    "red": ("#FDECEC", "#B03030", "#F3C2C2"), "blue": ("#EAF1FF", "#2457A7", "#C6D8F7"),
}


def _ver(v: str) -> tuple[int, ...]:
    out = []
    for p in v.split(".")[:3]:
        digits = "".join(ch for ch in p if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


NEW_API = _ver(st.__version__) >= (1, 49, 0)


def stretch() -> dict:
    return {"width": "stretch"} if NEW_API else {"use_container_width": True}


def show_df(df: pd.DataFrame, **kw):
    return st.dataframe(df, **stretch(), **kw)


def editor(df: pd.DataFrame, **kw):
    return st.data_editor(df, **stretch(), **kw)


def show_chart(fig, key: str | None = None):
    return st.plotly_chart(fig, key=key, **stretch())


def money(x, decimals: int = 0) -> str:
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return "n/a"
    return f"{'-' if x < 0 else ''}${abs(x):,.{decimals}f}"


CSS = """
<style>
.block-container { padding-top: 1.4rem; padding-bottom: 3rem; max-width: 1400px; }
.hero { background: linear-gradient(120deg, #1F3864 0%, #2457A7 60%, #0E9F8E 120%); color: white; padding: 22px 28px; border-radius: 16px; margin-bottom: 18px; }
.hero h1 { margin: 0; font-size: 1.75rem; font-weight: 700; color: white; letter-spacing: -0.01em; }
.hero p { margin: 4px 0 0 0; color: #DCE7F8; font-size: 0.95rem; }
.kpi { border-radius: 14px; padding: 14px 16px; border: 1px solid; min-height: 104px; box-sizing: border-box; }
.kpi .lab { font-size: 0.74rem; text-transform: uppercase; letter-spacing: .06em; opacity: .75; font-weight: 600; }
.kpi .val { font-size: 1.55rem; white-space: nowrap; font-weight: 700; line-height: 1.25; letter-spacing: -0.01em; }
.kpi .sub { font-size: 0.8rem; opacity: .8; margin-top: 2px; }
.chip { display:inline-block; padding: 3px 10px; margin: 2px 4px 2px 0; border-radius: 999px; font-size: .8rem; background:#EAF1FF; color:#2457A7; border:1px solid #C6D8F7; }
.chip.warn { background:#FFF6E0; color:#9A6A00; border-color:#F5DFA3; }
.stepper { font-size: .8rem; text-transform: uppercase; letter-spacing: .08em; color: #5B6B86; font-weight: 700; margin: 10px 0 2px 0; }
.score-row { display:flex; align-items:center; gap:10px; margin: 5px 0; font-size:.88rem; }
.score-row .n { width: 110px; font-weight:600; color:#172033; }
.score-row .b { flex:1; height:9px; background:#E6EBF4; border-radius:6px; overflow:hidden; }
.score-row .f { height:100%; border-radius:6px; }
div[data-testid="stTabs"] button { font-weight: 600; }
</style>
"""


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def hero(title: str, subtitle: str):
    st.markdown(f'<div class="hero"><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p></div>', unsafe_allow_html=True)


def kpi(label: str, value: str, sub: str = "", tone: str = "neutral"):
    bg, fg, border = TONES.get(tone, TONES["neutral"])
    st.markdown(f'<div class="kpi" style="background:{bg};color:{fg};border-color:{border}"><div class="lab">{html.escape(label)}</div>'
                f'<div class="val">{html.escape(value)}</div><div class="sub">{html.escape(sub) if sub else "&nbsp;"}</div></div>', unsafe_allow_html=True)


def chips(items: list[tuple[str, str]], warn: bool = False):
    st.markdown("".join(f'<span class="chip{" warn" if warn else ""}"><b>{html.escape(k)}</b>: {html.escape(str(v))}</span>' for k, v in items), unsafe_allow_html=True)


def score_bar(name: str, value: float):
    color = "#2E9E5B" if value >= 70 else "#F2A900" if value >= 45 else "#D64545"
    st.markdown(f'<div class="score-row"><div class="n">{html.escape(name)}</div><div class="b"><div class="f" style="width:{value:.0f}%;background:{color}"></div></div>'
                f'<div style="width:34px;text-align:right">{value:.0f}</div></div>', unsafe_allow_html=True)
