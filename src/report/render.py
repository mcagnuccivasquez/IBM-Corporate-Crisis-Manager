"""A5 report rendering: CaseState -> view model -> HTML -> PDF (session 6 redesign).

Three layers, each testable on its own:
1. `build_view(state)`: a PURE function that turns the validated CaseState into everything the
   page shows (counts, groupings, sorting, risk trend, the risk-by-version rail, "what changed").
   No I/O, no AI, nothing invented: every value is copied or counted from the case data.
2. `render_html(state)`: Jinja2 with autoescape ON (user posts/emails can contain HTML) and
   StrictUndefined (a template asking for data the view model doesn't have fails loudly).
3. `render_pdf(state, pdf_path)` / `render_pdfs([...])`: headless Chromium (Playwright) loads the
   page from a file:// URL with JavaScript OFF and every non-file request ABORTED, so the output
   is offline and identical every time; bundled IBM Plex fonts (OFL); A4; footer with case,
   version, classification and page X of Y as CSS @page margin boxes (Chromium's footer template
   cannot use web fonts, so it would fall back to a system font); bookmarks + tagged PDF;
   metadata set afterwards.
   One browser for several PDFs; works inside or outside an asyncio loop (Streamlit).

The narrative paragraphs come from A5's AI step (state.report.narrative, checked by code); this
module only displays them. Visual rules (see agents/A5_report_writer.md):
  1. risk level = colour + word + position on a 4-step scale (risk colours are used nowhere else);
  2. evidence strength / confidence = a monochrome bar meter (never risk colours);
  3. every source citation shows its category (current evidence, record, historical, informal,
     assumption, reference);
  4. action status = shape (empty / half / full / ticked dot) + word, readable in black and white.
"""

from __future__ import annotations

import asyncio
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, pass_context
from markupsafe import Markup, escape

from src.contracts import CaseState, Outlook
from src.kb import SOURCE_REGISTRY  # the fixed list of ACME files KB-01 ... KB-13
from src.report.checks import ID_PATTERN, check_other_agents, known_ids  # noqa: F401 (re-exported)

log = logging.getLogger(__name__)

REPORT_DIR = Path(__file__).resolve().parent
STATIC_DIR = REPORT_DIR / "static"
FONT_FILES = ["IBMPlexSans-Regular.woff2", "IBMPlexSans-Italic.woff2", "IBMPlexSans-SemiBold.woff2",
              "IBMPlexSans-Bold.woff2", "IBMPlexSerif-SemiBold.woff2", "IBMPlexMono-Regular.woff2"]

RISK_LEVELS = ["Low", "Medium", "High", "Critical"]
PRIORITY_ORDER = {"P1": 0, "P2": 1, "P3": 2}
PRIORITY_LABELS = {"P1": "P1 · now", "P2": "P2 · this week", "P3": "P3 · later"}
PRIORITY_GROUPS = [("P1", "P1 · Now (within 24h)"), ("P2", "P2 · This week"), ("P3", "P3 · Later")]
STATUS_LABELS = {
    "proposed": "Proposed", "approved": "Approved", "in_progress": "In progress", "completed": "Completed",
    "verified_effective": "Verified effective", "verified_ineffective": "Verified ineffective", "dropped": "Dropped",
}
CATEGORY_LABELS = {
    "incident_evidence": "Incident evidence", "company_record": "Company record",
    "historical_case": "Historical case (precedent only)", "informal_note": "Informal note (not policy)",
    "planning_assumption": "Planning assumption", "reference": "Reference / policy",
}
CATEGORY_TAGS = {  # visual rule 3: the short tag shown on every citation
    "incident_evidence": "current", "company_record": "record", "historical_case": "historical",
    "informal_note": "informal", "planning_assumption": "assumption", "reference": "reference",
}
BASIS_LABELS = {
    "company_data": "ACME data", "incident_evidence": "Case evidence",  # D-013
    "precedent": "ACME precedent", "general_knowledge": "General knowledge (not an ACME fact)",
}
TIMEFRAME_LABELS = {"24h": "within 24 hours", "7d": "within 7 days", "30d": "within 30 days"}
STRENGTH_LEVEL = {"weak": 1, "moderate": 2, "strong": 3}
CONFIDENCE_LEVEL = {"low": 1, "medium": 2, "high": 3}
DOMAINS = [("reputational", "Reputational"), ("economic", "Economic"), ("legal_regulatory", "Legal / regulatory")]

GLANCE_MAX_ACTIONS = 5    # page 1 caps (session 5, Matteo): more overflowed to page 2
GLANCE_MAX_QUESTIONS = 4
GLANCE_MAX_CHANGES = 5    # "What changed" on page 1, then "N more changes in section 7"
RAIL_VERSIONS = 6         # last N versions on the risk-by-version rail
CLASSIFICATION = "Internal · decision-support draft"
DISCLAIMER = "Recommends only; executes no recalls, notifications or public statements."
EMPTY = "None reported"

_BRACKET = re.compile(r"\[([^\[\]]+)\]")


# ---------------------------------------------------------------- small pure helpers

def claim_change_label(claim: dict, version: int) -> str:
    """New / changed / unchanged, with the version (agreed with Serdar, 2026-11-21)."""
    if claim.get("first_seen_version") == version:
        return f"New in v{version}"
    if claim.get("last_changed_version") == version:
        return f"Changed in v{version}"
    return f"No change since v{claim.get('last_changed_version') or claim.get('first_seen_version')}"


def group_claims(claims: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {"confirmed": [], "unconfirmed": [], "disproved_or_misleading": []}
    for c in claims:
        status = c.get("status")
        if status in ("disproved", "misleading"):
            groups["disproved_or_misleading"].append(c)
        elif status in groups:
            groups[status].append(c)
        else:
            raise ValueError(f"Claim {c.get('claim_id')} has unknown status {status!r}")
    return groups


def sort_actions(actions: list[dict]) -> list[dict]:
    """Priority (P1, P2, P3), then focus-related first (D-013), then the order in the state."""
    return sorted(actions, key=lambda a: (PRIORITY_ORDER.get(a.get("priority"), len(PRIORITY_ORDER)),
                                          0 if a.get("focus_related") is True else 1))


def cited_source_ids(state: dict) -> list[str]:
    """Every source ID referenced anywhere in the case, in first-seen order."""
    ids: list[str] = []

    def add(values):
        for v in values or []:
            if v not in ids:
                ids.append(v)

    for c in state.get("claims") or []:
        add(c.get("source_ids"))
        add(c.get("contradicted_by"))
        for h in c.get("change_history") or []:
            add(h.get("source_ids"))
    for block in (state.get("impacts") or {}).values():
        for imp in (block or {}).get("impacts") or []:
            add(imp.get("source_ids"))
    for a in state.get("actions") or []:
        add(a.get("basis_source_ids"))
        add(a.get("result_evidence_source_ids"))
    for entry in state.get("changelog") or []:
        add(entry.get("new_source_ids"))
    return ids


def risk_css(level: str | None) -> str:
    return level.lower() if level in RISK_LEVELS else "none"


def format_timestamp(value: Any) -> str:
    if not value:
        return EMPTY
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        return dt.strftime("%d %b %Y, %H:%M %Z").strip().rstrip(",")
    except ValueError:
        return str(value)


def _category(source_id: str, sources_by_id: dict) -> str | None:
    if source_id in sources_by_id:
        return sources_by_id[source_id].get("category")
    kb = SOURCE_REGISTRY.get(source_id)
    return kb.category if kb else None


# ---------------------------------------------------------------- risk trend + rail

def risk_rail(state: dict) -> list[dict]:
    """Risk level per version (from A0's changelog), the current version last; last N only."""
    levels: dict[int, str | None] = {}
    for e in state.get("changelog") or []:
        levels[e["version"]] = e.get("risk_to")
    levels[state["version"]] = (state.get("risk") or {}).get("level")
    return [{"version": v, "level": lvl, "css": risk_css(lvl), "current": v == state["version"]}
            for v, lvl in sorted(levels.items())][-RAIL_VERSIONS:]


def risk_trend(state: dict) -> dict:
    """First assessment / Unchanged since vX / Escalated from L (vN-1) / Lowered from L (vN-1)."""
    risk = state.get("risk") or {}
    level, prev, version = risk.get("level"), risk.get("previous_level"), state["version"]
    if version <= 1 or not prev:
        return {"kind": "first", "text": "First assessment"}
    if level == prev:
        since = version
        levels = {e["version"]: e.get("risk_to") for e in state.get("changelog") or []}
        while since - 1 in levels and levels[since - 1] == level:
            since -= 1
        return {"kind": "unchanged", "text": f"Unchanged since v{since}"}
    up = RISK_LEVELS.index(level) > RISK_LEVELS.index(prev) if level in RISK_LEVELS and prev in RISK_LEVELS else True
    return {"kind": "escalated" if up else "lowered",
            "text": f"{'Escalated' if up else 'Lowered'} from {prev} (v{version - 1})"}


# ---------------------------------------------------------------- what changed (with reasons)

def change_items(state: dict) -> list[dict]:
    """This version's changes, each with its reason: new evidence, claim changes, action changes
    (status moves and revisions from the histories), plus any A0 changelog line not covered."""
    v = state["version"]
    sources_by_id = {s["source_id"]: s for s in state.get("sources") or []}
    entry = next((e for e in state.get("changelog") or [] if e["version"] == v), None)
    items: list[dict] = []
    for sid in (entry or {}).get("new_source_ids") or []:
        items.append({"kind": "evidence", "id": sid,
                      "text": f"New evidence {sid}: {sources_by_id.get(sid, {}).get('title', EMPTY)}"})
    covered = set()
    for c in state.get("claims") or []:
        for h in c.get("change_history") or []:
            if h["version"] == v:
                move = f"new ({h['to']})" if h.get("from") is None else f"{h['from']} → {h['to']}"
                items.append({"kind": "claim", "id": c["claim_id"], "text": f"{c['claim_id']} {move}: {h['reason']}"})
                covered.add(c["claim_id"])
    for a in state.get("actions") or []:
        for h in a.get("status_history") or []:
            if h["version"] == v:
                if h.get("from") is None:
                    move = f"new ({h['to']})"
                elif h["from"] == h["to"]:
                    move = "revised"
                else:
                    move = f"{h['from']} → {h['to']}"
                items.append({"kind": "action", "id": a["action_id"], "text": f"{a['action_id']} {move}: {h['reason']}"})
                covered.add(a["action_id"])
    for line in [*((entry or {}).get("claim_changes") or []), *((entry or {}).get("action_changes") or [])]:
        first = line.split(" ", 1)[0]
        if first not in covered:  # e.g. "C-002 evidence weak → strong" (no history entry)
            items.append({"kind": "claim" if first.startswith("C-") else "action", "id": first, "text": line})
    return items


# ---------------------------------------------------------------- integrity checks (no AI)

def integrity_warnings(state: dict) -> list[str]:
    """Problems in the case data that the report shows in Appendix C instead of hiding them."""
    warnings = []
    impacts = state.get("impacts") or {}
    warnings += [f"Impact domain '{key}' is missing from the case data" for key, _ in DOMAINS if not impacts.get(key)]
    if not (state.get("risk") or {}).get("level"):
        warnings.append("Risk level is missing from the case data")
    sources = {s["source_id"] for s in state.get("sources") or []}
    unknown = [i for i in cited_source_ids(state) if i not in sources and i not in SOURCE_REGISTRY]
    if unknown:
        warnings.append(f"Cited but missing from the source register: {', '.join(unknown)}")
    versions = [e["version"] for e in state.get("changelog") or []]
    v = state["version"]
    if versions and versions[-1] != v:
        warnings.append(f"The change log ends at v{versions[-1]}, but this is v{v}")
    if v > 1 and v - 1 not in versions:
        warnings.append(f"This version replaces v{v - 1}, but the change log has no entry for v{v - 1}")
    return warnings


# ---------------------------------------------------------------- the view model

def _view_claim(c: dict, version: int, sources_by_id: dict) -> dict:
    return {**c, "change_label": claim_change_label(c, version),
            "strength_level": STRENGTH_LEVEL.get(c.get("evidence_strength"), 0)}


def _view_action(a: dict) -> dict:
    return {**a, "status_label": STATUS_LABELS.get(a["status"], a["status"]),
            "priority_label": PRIORITY_LABELS.get(a["priority"], a["priority"])}


def build_view(state: CaseState | dict) -> dict:
    """PURE: everything the report shows, computed from the case data. No I/O, no AI."""
    s = normalise(state).model_dump(mode="json")
    v = s["version"]
    sources_by_id = {src["source_id"]: src for src in s["sources"]}
    claims = [_view_claim(c, v, sources_by_id) for c in s["claims"]]
    groups = group_claims(claims)
    actions = [_view_action(a) for a in sort_actions(s["actions"])]
    live = [a for a in actions if a["status"] != "dropped"]
    p1 = [a for a in live if a["priority"] == "P1"]
    open_q = [q for q in s["open_questions"] if q.get("closed_in_version") is None]
    risk = s["risk"] or {}
    level, prev = risk.get("level"), risk.get("previous_level")
    changes = change_items(s) if v > 1 else []
    narrative = s["report"]["narrative"] if s["report"] else {}
    cited = cited_source_ids(s)
    closure = s["closure"] or {}
    actions_by_id = {a["action_id"]: a for a in actions}
    reached = lambda *st: sum(1 for a in live if a["status"] in st)  # noqa: E731
    return {
        "case_id": s["case_id"], "version": v, "replaces": v - 1 if v > 1 else None,
        "status": s["status"], "is_closed": s["status"] == "closed", "focus": s.get("focus"),
        "generated_at": format_timestamp(s.get("updated_at")), "classification": CLASSIFICATION,
        "disclaimer": DISCLAIMER, "empty": EMPTY,
        "risk": {
            "level": level, "previous_level": prev, "css": risk_css(level), "trend": risk_trend(s),
            "scale": [{"level": L, "css": risk_css(L), "current": L == level, "previous": L == prev and v > 1}
                      for L in RISK_LEVELS],
            "confidence": risk.get("evidence_confidence"),
            "confidence_level": CONFIDENCE_LEVEL.get(risk.get("evidence_confidence"), 0),
            "max_domain_score": risk.get("max_domain_score"), "floors": risk.get("floors_applied") or [],
            "reasons": risk.get("reasons") or [], "rail": risk_rail(s),
        },
        "narrative": {k: (narrative.get(k) or None) for k in
                      ("executive_summary", "situation", "changes_summary", "closure_summary")},
        # A5's case-data warnings are shown under "Checks on the case data" (integrity_warnings)
        "narrative_warnings": ([w for w in s["report"]["narrative_warnings"] if not w.startswith("Case data: ")]
                               if s["report"] and s["report"]["narrative_warnings"] is not None else None),
        "evidence": groups,
        "evidence_counts": {k: len(val) for k, val in groups.items()} | {"total": len(claims)},
        "action_pipeline": [  # cumulative: every later stage also counts as having passed the earlier ones
            {"stage": "Proposed", "count": len(live)},
            {"stage": "Approved", "count": reached("approved", "in_progress", "completed", "verified_effective", "verified_ineffective")},
            {"stage": "Completed", "count": reached("completed", "verified_effective", "verified_ineffective")},
            {"stage": "Verified effective", "count": reached("verified_effective")},
        ],
        "actions_total": len(actions), "dropped": len(actions) - len(live),
        "glance": {
            "p1": p1[:GLANCE_MAX_ACTIONS], "p1_more": max(0, len(p1) - GLANCE_MAX_ACTIONS),
            "questions": open_q[:GLANCE_MAX_QUESTIONS], "questions_more": max(0, len(open_q) - GLANCE_MAX_QUESTIONS),
            "changes": changes[:GLANCE_MAX_CHANGES], "changes_more": max(0, len(changes) - GLANCE_MAX_CHANGES),
        },
        "domains": [{"key": k, "label": lbl, "block": s["impacts"].get(k)} for k, lbl in DOMAINS],
        "stakeholders": s["stakeholders"],
        "action_groups": [{"priority": p, "label": lbl, "actions": [a for a in actions if a["priority"] == p]}
                          for p, lbl in PRIORITY_GROUPS],
        "actions_by_id": actions_by_id,
        "outlook": s["outlook"] or Outlook().model_dump(mode="json"),
        "changes": changes,
        "changelog_entry": next((e for e in s["changelog"] if e["version"] == v), None),
        "open_questions": open_q,
        "closure": {"remaining_risk": closure.get("remaining_risk"),
                    "open_actions": [actions_by_id.get(i, {"action_id": i, "title": None, "status_label": None})
                                     for i in closure.get("open_actions") or []],
                    "reopen_conditions": closure.get("reopen_conditions") or []},
        "cited_sources": [{**sources_by_id[i], "category_label": CATEGORY_LABELS.get(sources_by_id[i]["category"], sources_by_id[i]["category"]),
                           "file_name": (sources_by_id[i].get("file") or "").split("/")[-1]}
                          for i in cited if i in sources_by_id],
        "integrity_warnings": integrity_warnings(s),
        "other_agent_warnings": check_other_agents(s),
        "unresolved_qa": [i for i in (s["qa"] or {}).get("issues", []) if not i.get("resolved")],
        "claim_history": [{"claim_id": c["claim_id"], **h} for c in s["claims"] for h in c["change_history"]],
        "action_history": [{"action_id": a["action_id"], **h} for a in s["actions"] for h in a["status_history"]],
        # for the ID links in the template
        "_known_ids": known_ids(s), "_sources_by_id": sources_by_id,
    }


def normalise(state: CaseState | dict) -> CaseState:
    """Every input goes through the contract: defaults for optional data, loud failure for bad data."""
    return state if isinstance(state, CaseState) else CaseState.model_validate(state)


# ---------------------------------------------------------------- ID links with category tags

def _id_html(id_: str, ids: set[str], sources_by_id: dict) -> str:
    cat = _category(id_, sources_by_id) if id_.startswith(("U-", "KB-")) else None
    tag = f'<span class="cat cat-{cat}">{CATEGORY_TAGS.get(cat, cat)}</span>' if cat else ""
    if id_ in ids:
        return f'<a class="ref" href="#ref-{id_}">{id_}{tag}</a>'
    if id_ in SOURCE_REGISTRY:
        return f'<span class="ref">{id_}{tag}</span>'  # real ACME file mentioned, not registered here
    return f'<span class="ref ref-unknown" title="unknown source">{id_}<span class="cat">unknown</span></span>'


def _link_plain(text: str, ids: set[str], sources_by_id: dict) -> str:
    out, pos = [], 0
    for m in ID_PATTERN.finditer(text):
        out.append(str(escape(text[pos:m.start()])))
        out.append(_id_html(m.group(0), ids, sources_by_id))
        pos = m.end()
    out.append(str(escape(text[pos:])))
    return "".join(out)


def linkify(text: Any, ids: set[str], sources_by_id: dict | None = None) -> Markup:
    """Escape text; [C-001, U-01] becomes a small superscript citation, other IDs become links;
    source IDs carry their category tag (visual rule 3)."""
    if text is None or text == "":
        return Markup("")
    sources_by_id = sources_by_id or {}
    text = str(text)
    out, pos = [], 0
    for m in _BRACKET.finditer(text):
        parts = [p.strip() for p in m.group(1).split(",")]
        if parts and all(ID_PATTERN.fullmatch(p) for p in parts):
            out.append(_link_plain(text[pos:m.start()].rstrip(" "), ids, sources_by_id))
            out.append('<sup class="cite">' + " ".join(_id_html(p, ids, sources_by_id) for p in parts) + "</sup>")
            pos = m.end()
    out.append(_link_plain(text[pos:], ids, sources_by_id))
    return Markup("".join(out))


@pass_context
def _linkify_filter(ctx, text):
    vm = ctx["vm"]
    return linkify(text, vm["_known_ids"], vm["_sources_by_id"])


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(REPORT_DIR), autoescape=True, undefined=StrictUndefined,
                      trim_blocks=True, lstrip_blocks=True)
    env.filters["linkify"] = _linkify_filter
    env.filters["css_string"] = css_string
    env.globals.update(
        risk_css=risk_css,
        category_label=lambda c: CATEGORY_LABELS.get(c, c or EMPTY),
        basis_label=lambda b: BASIS_LABELS.get(b, b or EMPTY),
        timeframe_label=lambda t: TIMEFRAME_LABELS.get(t, t or EMPTY),
        status_label=lambda st: STATUS_LABELS.get(st, st or EMPTY),
        fonts=FONT_FILES,
        footer_text=footer_text,
    )
    return env


def render_html(state: CaseState | dict) -> str:
    """The report page. CSS and fonts resolve through <base href> = the static folder."""
    return _env().get_template("template.html").render(vm=build_view(state), base_href=STATIC_DIR.as_uri() + "/")


# ---------------------------------------------------------------- PDF

def css_string(text: Any) -> Markup:
    """A quoted CSS string for the page footer. Quotes, backslashes, < > & and control
    characters become CSS escapes, so case data can never close the <style> block."""
    out = [f"\\{ord(ch):x} " if ch in '"\\<>&' or ord(ch) < 0x20 else ch for ch in str(text)]
    return Markup('"' + "".join(out) + '"')


MARGIN_BOX_CHROMIUM = 131  # first Chromium that prints CSS @page margin boxes (Playwright 1.49)


def _chromium_major(version: str) -> int:
    try:
        return int(str(version).split(".")[0])
    except ValueError:
        return 0


def _fallback_footer(case_id: str, version: int) -> str:
    """Chromium's own footer, only for browsers older than MARGIN_BOX_CHROMIUM (they ignore the
    CSS footer). It cannot use the bundled fonts, so it falls back to a system sans-serif."""
    return ('<div style="font-size:6.5pt;color:#5b6573;width:100%;padding:0 14mm;display:flex;'
            'justify-content:space-between;font-family:Helvetica,Arial,sans-serif;">'
            f'<span>{escape(footer_text(case_id, version))}</span>'
            '<span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span></div>')


def footer_text(case_id: str, version: int) -> str:
    """Left footer on every page (printed through CSS @page margin boxes, in the report font;
    Chromium's own footer template cannot use web fonts)."""
    return f"{case_id} · v{version} · {CLASSIFICATION} · {DISCLAIMER}"


def render_pdf(state: CaseState | dict, pdf_path: str | Path) -> Path:
    """Pipeline interface: render(state, pdf_path) -> Path. Writes exactly `pdf_path`, never
    overwrites, and keeps the rendered HTML next to it (report_vN.html) for audit."""
    return render_pdfs([(state, pdf_path)])[0]


def render_pdfs(jobs: list[tuple[CaseState | dict, str | Path]]) -> list[Path]:
    """Several reports with ONE browser. Checks every target first (nothing is overwritten)."""
    prepared = []
    for state, pdf_path in jobs:
        cs = normalise(state)
        out = Path(pdf_path)
        if out.exists():
            raise FileExistsError(f"{out} already exists; report versions are never overwritten")
        out.parent.mkdir(parents=True, exist_ok=True)
        html_path = out.with_suffix(".html")
        html_path.write_text(render_html(cs), encoding="utf-8")
        prepared.append((cs, out, html_path))
    try:
        asyncio.get_running_loop()
    except RuntimeError:  # no event loop in this thread: print directly
        return _print_all(prepared)
    # Playwright's sync API refuses to run inside an event loop (session 2): use a worker thread.
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_print_all, prepared).result()


def _print_all(prepared: list[tuple[CaseState, Path, Path]]) -> list[Path]:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright  # imported here so HTML-only use needs no browser

    done = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        css_footer = _chromium_major(browser.version) >= MARGIN_BOX_CHROMIUM
        if not css_footer:
            log.warning("Chromium %s is older than %s: footer printed with a system font; "
                        "upgrade with: pip install -U playwright && python -m playwright install chromium",
                        browser.version, MARGIN_BOX_CHROMIUM)
        try:
            context = browser.new_context(java_script_enabled=False)
            # offline and identical every time: only file:// requests (page, CSS, fonts) are allowed
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith("file:")
                          else route.abort())
            for cs, out, html_path in prepared:
                page = context.new_page()
                page.set_default_timeout(30_000)
                try:
                    page.goto(html_path.as_uri(), wait_until="load")
                    _pdf(page, out, cs, css_footer)
                except PlaywrightError as e:
                    raise RuntimeError(f"PDF rendering failed for {out}: {e}") from e
                finally:
                    page.close()
                _set_metadata(out, cs)
                done.append(out)
        finally:
            browser.close()
    return done


def _pdf(page, out: Path, cs: CaseState, css_footer: bool = True) -> None:
    # page size, margins and the footer come from the CSS @page rule (report.css + template head)
    args = dict(path=str(out), format="A4", print_background=True, prefer_css_page_size=True)
    if not css_footer:  # old Chromium ignores @page margin boxes: use its own footer instead
        args.update(display_header_footer=True, header_template="<span></span>",
                    footer_template=_fallback_footer(cs.case_id, cs.version))
    try:
        page.pdf(**args, outline=True, tagged=True)  # bookmarks + accessible structure
    except TypeError:  # older Playwright without these options
        log.info("Playwright without outline/tagged support: rendering %s without bookmarks", out)
        page.pdf(**args)


def _set_metadata(out: Path, cs: CaseState) -> None:
    import pymupdf  # already a project dependency (KB extraction); no new package needed

    level = cs.risk.level if cs.risk else "not assessed"
    doc = pymupdf.open(out)
    try:
        doc.set_metadata({
            "title": f"Crisis Management Report {cs.case_id} v{cs.version}",
            "author": "ACME Crisis Manager (A5 Report Writer)",
            "subject": f"ACME crisis case {cs.case_id}, version {cs.version}, risk {level}, status {cs.status}",
            "keywords": f"ACME, crisis management, {cs.case_id}, v{cs.version}, risk {level}",
            "creator": "ACME Crisis Manager", "producer": "Playwright Chromium + PyMuPDF",
        })
        doc.saveIncr()  # keeps bookmarks and the tagged structure
    finally:
        doc.close()


if __name__ == "__main__":
    # Regenerate a report: python -m src.report.render <state_vN.json> <out.pdf>
    import json
    import sys

    if len(sys.argv) != 3:
        sys.exit("usage: python -m src.report.render <state.json> <out.pdf>")
    print(render_pdf(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), sys.argv[2]))
