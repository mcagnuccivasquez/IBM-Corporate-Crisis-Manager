"""Case timeline: the risk level per version and what drove each change, plus how the
action statuses moved. Read-only, built from the saved states (no API calls).

Shown on the Crisis Manager page (src/ui/crisis_manager.py): sidebar button "Case timeline" opens a dialog.
Risk levels use the fixed status colours (Low good · Medium warning · High serious ·
Critical critical), always next to the level written out, never colour alone.
"""

from __future__ import annotations

from html import escape

import altair as alt
import pandas as pd
import streamlit as st

from src import pipeline
from src.contracts import CaseState

LEVELS = ["Low", "Medium", "High", "Critical"]
LEVEL_COLORS = {"Low": "#0aac23", "Medium": "#fbb315", "High": "#f18a59", "Critical": "#dc3c3d"}
STATUS_ORDER = ["proposed", "approved", "in_progress", "completed", "verified_effective", "verified_ineffective", "dropped"]
STATUS_STYLE = {  # background, text: text carries the meaning, the tint only groups
    "proposed": ("#f3f4f6", "#4b5563"), "approved": ("#eef2ff", "#3730a3"), "in_progress": ("#e0ecfb", "#1e4e8c"),
    "completed": ("#e6f4ea", "#1e6b33"), "verified_effective": ("#0aac23", "#ffffff"),
    "verified_ineffective": ("#dc3c3d", "#ffffff"), "dropped": ("#f3f4f6", "#9ca3af"),
}


def _short(text: str, n: int = 90) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def versions(case_id: str) -> list[CaseState]:
    out = []
    latest = pipeline.load_state(case_id)
    for v in range(1, (latest.version if latest else 0) + 1):
        try:
            s = pipeline.load_state(case_id, v)
        except Exception:  # noqa: BLE001 - a missing or old-format version is skipped, not fatal
            continue
        if s is not None:
            out.append(s)
    return out


def timeline_rows(states: list[CaseState]) -> list[dict]:
    """One row per version: level, the user's message, and the status moves that version made."""
    rows = []
    for s in states:
        entry = next((e for e in s.changelog if e.version == s.version), None)
        moves = [a for a in (entry.action_changes if entry else []) if "→" in a]
        confirmed = [c for c in (entry.claim_changes if entry else []) if "confirmed" in c and "unconfirmed" not in c]
        level = s.risk.level if s.risk else None
        rows.append({
            "version": s.version,
            "level": level,
            "rank": LEVELS.index(level) if level in LEVELS else None,
            "change": (f"{entry.risk_from} → {entry.risk_to}" if entry and entry.risk_from and entry.risk_from != entry.risk_to
                       else ("first assessment" if s.version == 1 else "unchanged")),
            "message": _short(s.turn_input.user_text if s.turn_input else ""),
            "moves": moves,
            "confirmed": len(confirmed),
            "floors": ", ".join(s.risk.floors_applied) if s.risk else "",
            "closed": s.status == "closed",
        })
    return rows


def action_grid(states: list[CaseState]) -> tuple[list[int], list[dict]]:
    """Actions whose status changed at least once, with their status in every version."""
    if not states:
        return [], []
    vs = [s.version for s in states]
    final = states[-1]
    rows = []
    for a in final.actions:
        if all(h.to == a.status_history[0].to for h in a.status_history) and a.status == "proposed":
            continue
        cells = []
        for s in states:
            x = s.action(a.action_id)
            cells.append(x.status if x else None)
        rows.append({"action_id": a.action_id, "title": _short(a.title, 60), "cells": cells})
    return vs, rows


def risk_chart(rows: list[dict]) -> alt.Chart:
    pts = [r for r in rows if r["rank"] is not None]
    # Label above the point, unless the step line comes down into it from above (then below).
    df = pd.DataFrame([{**r, "moves_text": "; ".join(r["moves"]) or "no status change",
                        "label": f"v{r['version']} · {r['level']}",
                        "below": i > 0 and pts[i - 1]["rank"] > r["rank"]} for i, r in enumerate(pts)])
    x = alt.X("version:O", title="Report version", axis=alt.Axis(labelAngle=0, labelExpr="'v' + datum.value",
                                                                 domainColor="#c2c2c2", tickColor="#c2c2c2"))
    y = alt.Y("rank:Q", title=None, scale=alt.Scale(domain=[-0.4, 3.4]),
              axis=alt.Axis(values=[0, 1, 2, 3], labelExpr="['Low','Medium','High','Critical'][datum.value]",
                            gridColor="#e7e7e7", domain=False, ticks=False))
    tooltip = [alt.Tooltip("label:N", title="Version"), alt.Tooltip("change:N", title="Risk"),
               alt.Tooltip("floors:N", title="Floors"), alt.Tooltip("message:N", title="Team message"),
               alt.Tooltip("moves_text:N", title="Action moves")]
    line = alt.Chart(df).mark_line(interpolate="step-after", strokeWidth=2, color="#5b6472").encode(x=x, y=y)
    hit = alt.Chart(df).mark_point(size=500, opacity=0).encode(x=x, y=y, tooltip=tooltip)  # hit target > mark
    dots = alt.Chart(df).mark_point(size=150, filled=True, opacity=1, stroke="#ffffff", strokeWidth=2).encode(
        x=x, y=y, tooltip=tooltip,
        color=alt.Color("level:N", scale=alt.Scale(domain=LEVELS, range=[LEVEL_COLORS[lv] for lv in LEVELS]), legend=None))
    text = dict(fontSize=12, fontWeight=600, color="#1f2937")
    above = alt.Chart(df).transform_filter("!datum.below").mark_text(dy=-16, **text).encode(x=x, y=y, text="level:N")
    below = alt.Chart(df).transform_filter("datum.below").mark_text(dy=20, **text).encode(x=x, y=y, text="level:N")
    return (line + dots + above + below + hit).properties(height=230).configure_view(stroke=None).configure_axis(
        labelFont="IBM Plex Sans", titleFont="IBM Plex Sans", labelColor="#4b5563", titleColor="#4b5563")


def _chip(status: str | None) -> str:
    if status is None:
        return '<td class="tl-cell"><span class="tl-none">·</span></td>'
    bg, fg = STATUS_STYLE.get(status, ("#f3f4f6", "#4b5563"))
    return f'<td class="tl-cell"><span class="tl-chip" style="background:{bg};color:{fg}">{escape(status.replace("_", " "))}</span></td>'


def _grid_html(vs: list[int], rows: list[dict]) -> str:
    head = "".join(f"<th>v{v}</th>" for v in vs)
    body = "".join(
        f'<tr><td class="tl-act"><b>{escape(r["action_id"])}</b> {escape(r["title"])}</td>{"".join(_chip(c) for c in r["cells"])}</tr>'
        for r in rows)
    return ('<style>.tl-t{border-collapse:collapse;width:100%;font-family:"IBM Plex Sans",sans-serif;font-size:13px}'
            '.tl-t th{text-align:center;color:#6b7280;font-weight:600;padding:6px;border-bottom:1px solid #e7e7e7}'
            '.tl-t th:first-child{text-align:left}.tl-t td{padding:6px;border-bottom:1px solid #f1f1f1}'
            '.tl-act{color:#1f2937;min-width:260px}.tl-cell{text-align:center;white-space:nowrap}'
            '.tl-chip{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px}.tl-none{color:#c2c2c2}</style>'
            f'<table class="tl-t"><thead><tr><th>Action</th>{head}</tr></thead><tbody>{body}</tbody></table>')


def render(case_id: str) -> None:
    """The timeline content (opened from the sidebar button in a dialog on the Crisis Manager page)."""
    states = versions(case_id)
    if not states:
        st.info("No report version yet.")
        return
    rows = timeline_rows(states)
    st.markdown("**Risk level per version.** Hover a point for the team's message and the action moves behind it.")
    chart_tab, table_tab = st.tabs(["Chart", "Table"])
    with chart_tab:
        st.altair_chart(risk_chart(rows), use_container_width=True)
    with table_tab:
        st.dataframe(pd.DataFrame([{"Version": f"v{r['version']}", "Risk": r["level"], "Change": r["change"],
                                    "Floors": r["floors"], "Team message": r["message"],
                                    "Action moves": "; ".join(r["moves"])} for r in rows]),
                     hide_index=True, use_container_width=True)
    for r in rows:
        moves = " · ".join(r["moves"]) or "no action status change"
        closed = " · **case closed**" if r["closed"] else ""
        st.markdown(f"**v{r['version']}** · {r['level']} ({r['change']}){closed}  \n"
                    f"<span style='color:#6b7280'>“{escape(r['message'])}”</span>  \n"
                    f"<span style='font-size:13px'>{escape(moves)}</span>", unsafe_allow_html=True)
    vs, grid = action_grid(states)
    if grid:
        st.markdown("**How the actions moved.** Only actions whose status changed are shown.")
        st.html(_grid_html(vs, grid))
