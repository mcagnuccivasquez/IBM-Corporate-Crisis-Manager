"""A5 test cases (session 6): one case through v1 -> v2 -> v3 -> closing version, plus an edge case.

Built in code from tests/fixtures/a5_sample_state_v1.json (S1-like, ACME facts from the KB).
Each version's changelog entry is made with A0's own `diff.build_changelog_entry`, like the pipeline.
These are TEST DATA (hand-written agent outputs), not real agent results.

- v1      first assessment
- v2      risk unchanged (High -> High), action changes (completed, approved, new)
- v3      risk escalated (High -> Critical), new evidence, a disproved claim, an action verified effective
- v4      closing version (risk lowered Critical -> High, closure filled)
- edge    empty lists, 40 claims, 25 actions, very long strings, HTML/script in user text, Turkish
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from src.contracts import Action, CaseState, Claim, ClaimChange, Closure, OpenQuestion, Source
from src.diff import build_changelog_entry

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "fixtures" / "a5_sample_state_v1.json"


def _source(sid: str, title: str, version: int, date: str) -> Source:
    return Source(source_id=sid, title=title, origin="user_text", date=date, category="incident_evidence",
                  time_relevance="current", reliability_note="Reported by the user in the chat", added_in_version=version)


def _move_action(s: CaseState, aid: str, to: str, reason: str, evidence: str) -> None:
    a = s.action(aid)
    a.status_history.append(a.status_history[-1].model_copy(update={
        "version": s.version, "from_": a.status, "to": to, "reason": reason}))
    a.status = to
    a.result_evidence_source_ids = list(dict.fromkeys(a.result_evidence_source_ids + [evidence]))


def _move_claim(s: CaseState, cid: str, to: str, reason: str, sources: list[str], strength: str | None = None) -> None:
    c = s.claim(cid)
    c.change_history.append(ClaimChange(version=s.version, from_=c.status, to=to, reason=reason, source_ids=sources))
    c.status, c.last_changed_version = to, s.version
    c.source_ids = list(dict.fromkeys(c.source_ids + sources))
    if strength:
        c.evidence_strength = strength


def _next(prev: CaseState, timestamp: str) -> CaseState:
    s = prev.model_copy(deep=True)
    s.version = prev.version + 1
    s.updated_at = datetime.fromisoformat(timestamp)
    return s


def _finish(prev: CaseState | None, s: CaseState, narrative: dict) -> CaseState:
    if prev is not None:
        s.changelog = s.changelog + [build_changelog_entry(prev, s)]
    s.report.narrative = narrative
    s.report.narrative_warnings = []
    return CaseState.model_validate(s.model_dump())  # every contract validator


def v1() -> CaseState:
    s = CaseState.model_validate_json(SAMPLE.read_text(encoding="utf-8"))
    s.report.narrative_warnings = []
    return s


def v2() -> CaseState:
    """Risk unchanged; the user reports progress on two actions; a new action."""
    prev = v1()
    s = _next(prev, "2026-11-22T09:00:00+01:00")
    s.risk.previous_level = "High"  # the risk engine sets it; the level stays High
    s.sources.append(_source("U-02", "User message: the customer sent the unit; Elena approved the hold; a DE retailer asked about stock", 2, "2026-11-22"))
    _move_action(s, "ACT-001", "completed", "User: the customer's unit has arrived at Quality", "U-02")
    _move_action(s, "ACT-002", "approved", "User: Elena Rossi approved the hold on both batches", "U-02")
    retailer = s.action("ACT-003").model_copy(deep=True)
    retailer.action_id = "ACT-005"
    retailer.title = "Answer the DE retailer with factual guidance on PCX-100 stock"
    retailer.what_it_does = "DRAFT – requires approval by Anna Keller and Elena Rossi: thank the retailer, explain the hold on the September batches, promise an update after the lab result."
    retailer.priority, retailer.options_considered, retailer.result_evidence_source_ids = "P2", [], []
    retailer.status, retailer.basis_source_ids = "proposed", ["KB-08", "KB-13"]
    retailer.status_history = [retailer.status_history[0].model_copy(update={"version": 2, "from_": None, "to": "proposed",
                                                                              "reason": "A DE retailer asked whether to pull stock (U-02)"})]
    s.actions.append(retailer)
    s.open_questions.append(OpenQuestion(question="Which retailers hold PCX-2609-A or PCX-2609-B stock?", owner="Luca Ferri", raised_in_version=2))
    return _finish(prev, s, {
        "executive_summary": "The smoke report is still unconfirmed [C-001]; risk stays High because of floor F1. The unit is at Quality [ACT-001] and the hold is approved [ACT-002].",
        "situation": "The customer sent the unit to Quality and Elena Rossi approved the hold on both September batches [U-02]. A DE retailer asked about stock [U-02].",
        "changes_summary": "Risk is unchanged at High: the smoke report is still unconfirmed and floor F1 still applies [C-001]. ACT-001 is completed, ACT-002 approved, ACT-005 added for the retailer [U-02].",
    })


def v3() -> CaseState:
    """Risk escalates; new evidence; one claim disproved; one action verified effective."""
    prev = v2()
    s = _next(prev, "2026-11-24T09:00:00+01:00")
    s.sources.append(_source("U-03", "User message: Quality lab result on 2 PCX-2609-B units", 3, "2026-11-24"))
    s.sources.append(_source("U-04", "User message: brand check of the viral photo", 3, "2026-11-24"))
    _move_claim(s, "C-001", "confirmed", "Quality: one PCX-2609-B unit shut down above the 75 °C threshold", ["U-03"], "strong")
    photo = s.claim("C-001").model_copy(deep=True)
    photo.claim_id, photo.text = "C-005", "The viral photo shows an ACME PCX-100 charger"
    photo.status, photo.evidence_strength, photo.source_ids, photo.contradicted_by = "disproved", "strong", ["U-01", "U-04"], ["U-04"]
    photo.first_seen_version = photo.last_changed_version = 3
    photo.change_history = [ClaimChange(version=3, from_=None, to="disproved",
                                        reason="The photo shows another brand's charger (brand check)", source_ids=["U-04"])]
    s.claims.append(photo)
    _move_action(s, "ACT-001", "verified_effective", "User: Quality received and tested the unit; the result is in", "U-03")
    _move_action(s, "ACT-002", "completed", "User: the warehouse hold on both batches is in place", "U-03")
    s.risk.previous_level, s.risk.level = "High", "Critical"
    s.risk.floors_applied = ["F1", "F2"]
    s.risk.reasons = s.risk.reasons + ["F2: hazardous defect confirmed in a market unit -> Critical"]
    s.risk.evidence_confidence = "medium"
    return _finish(prev, s, {
        "executive_summary": "A defect is confirmed in one PCX-2609-B unit [C-001, U-03]; risk rose to Critical (floor F2). The viral photo is from another brand [C-005].",
        "situation": "Quality tested 2 returned units; one shut down above the threshold [C-001, U-03]. The viral photo shows another brand's charger [C-005, U-04].",
        "changes_summary": "Risk escalated from High to Critical because a hazardous defect was confirmed in a market unit (F2) [C-001, U-03]. ACT-001 is verified effective; the hold ACT-002 is completed.",
    })


def v4_closed() -> CaseState:
    """The user closes the case: risk lowered (F4: the hold is verified effective)."""
    prev = v3()
    s = _next(prev, "2026-11-29T09:00:00+01:00")
    s.sources.append(_source("U-05", "User message: no new smoke reports in 5 days; batch A samples within spec", 4, "2026-11-29"))
    _move_action(s, "ACT-002", "verified_effective", "User: no new smoke or fire reports in the past 5 days", "U-05")
    s.status = "closed"
    s.risk.previous_level, s.risk.level = "Critical", "High"
    s.risk.reasons = s.risk.reasons + ["F4: level lowered because ACT-002 was verified effective"]
    open_ids = [a.action_id for a in s.actions if a.status in ("proposed", "approved", "in_progress")]
    s.closure = Closure(remaining_risk="High (evidence confidence: medium)", open_actions=open_ids,
                        reopen_conditions=["A new smoke, fire or injury report involving PCX-100",
                                           "Quality finds a defect in batch PCX-2609-A samples"])
    return _finish(prev, s, {
        "executive_summary": "The case is closed. The hold is verified effective [ACT-002, U-05]; risk is High while the confirmed defect is handled.",
        "situation": "No new smoke reports in 5 days and batch A samples are within spec [U-05].",
        "changes_summary": "Risk lowered from Critical to High because the hold ACT-002 was verified effective (F4) [U-05].",
        "closure_summary": "Closed with High remaining risk; ACT-003, ACT-004 and ACT-005 stay open. Reopen on a new smoke report or a batch A defect.",
    })


TURKISH = "Müşteri şikâyeti: ç ğ ı İ ö ş ü — şarj cihazı 75 °C üzerinde ısındı, maliyet 30 €, “alıntı” ve ‘tek tırnak’"
LONG_WORD = "PCX-2609-B-" + "A" * 180
LONG_URL = "https://townsquare.example/posts/" + "x" * 160 + "?ref=share&utm_source=" + "y" * 60


def edge() -> CaseState:
    """Stress case: many items, long strings, HTML in user text, Turkish, empty lists."""
    s = v1()
    s.turn_input.user_text = "<script>alert('x')</script> <b>bold</b> " + TURKISH
    base_claim, base_action = s.claims[0], s.action("ACT-001")
    statuses = ["confirmed", "unconfirmed", "disproved", "misleading"]
    claims = []
    for i in range(1, 41):
        st = statuses[i % 4]
        c = base_claim.model_copy(deep=True)
        c.claim_id, c.status = f"C-{i:03d}", st
        c.text = f"Claim {i}: " + (f"<script>alert({i})</script> " if i == 1 else "") + (TURKISH if i == 2 else "") + \
                 (LONG_WORD if i == 3 else "") + (LONG_URL if i == 4 else "") + " " + "evidence text " * (8 if i % 5 == 0 else 1)
        c.change_history = [c.change_history[0].model_copy(update={"to": st})]
        c.contradicted_by = ["U-01"] if st in ("disproved", "misleading") else []
        claims.append(c)
    s.claims = claims
    pr = ["P1", "P2", "P3"]
    st_cycle = ["proposed", "approved", "in_progress", "completed", "dropped"]
    actions = []
    for i in range(1, 26):
        a = base_action.model_copy(deep=True)
        a.action_id, a.priority, a.status = f"ACT-{i:03d}", pr[i % 3], st_cycle[i % 5]
        a.title = f"Action {i}: " + ("<img src=x onerror=alert(1)> " if i == 1 else "") + ("çğıİöşü " if i == 2 else "") + "check the PCX-100 batch"
        a.what_it_does = (LONG_WORD + " " if i == 3 else "") + "What it does, in one sentence. " * (6 if i == 4 else 1)
        a.status_history = [a.status_history[0].model_copy(update={"to": a.status})]
        actions.append(a)
    s.actions = actions
    s.stakeholders, s.open_questions = [], []
    s.impacts.economic = None
    s.report.narrative = {"executive_summary": "<script>alert('n')</script> Stress test summary " + TURKISH,
                          "situation": LONG_URL + " " + LONG_WORD}
    s.report.narrative_warnings = []
    return CaseState.model_validate(s.model_dump())


ALL = {"v1": v1, "v2": v2, "v3": v3, "v4_closed": v4_closed, "edge": edge}
