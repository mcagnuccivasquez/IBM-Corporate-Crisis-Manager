"""Session 5 (Matteo, before the live S1 v1 -> v4 run on 7 Dec): versions 2-4, the close-out and
the page-1 cap, plus the whole S1 case v1 -> v4 offline through the real pipeline.

The v2 state follows scenario S1 turn 2 (lab result: C-001 unconfirmed -> confirmed, risk
High -> Critical, ACT-001 completed, a new action for the DE retailer). Its changelog entry is
built with A0's own `diff.build_changelog_entry`, exactly like the pipeline does.
Fake Claude everywhere: no API key, no cost.

Run: python -m pytest tests/test_a5_multiturn.py -v
"""

import copy
import json
import re
from pathlib import Path

import pytest

from src import pipeline
from src.agents import a3_actions as a3, a5_report as a5
from src.contracts import CaseState, ClaimChange, Closure, Source
from src.diff import build_changelog_entry
from src.report import render
from tests.test_a3_actions import FakeClient as A3Fake, HOLD
from tests.test_a5_narrative import FakeClient as A5Fake, NO_ISSUES

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "fixtures" / "a5_sample_state_v1.json"
S1 = ROOT / "tests" / "scenarios" / "S1"


@pytest.fixture(autouse=True)
def tmp_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("ACME_CASES_DIR", str(tmp_path))
    monkeypatch.setenv("ACME_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("ACME_MODEL_LIGHT", "claude-haiku-5-5")
    return tmp_path


@pytest.fixture
def v1():
    return CaseState.model_validate_json(SAMPLE.read_text(encoding="utf-8"))


def make_v2(v1: CaseState) -> CaseState:
    """S1 turn 2 as A1-A4 would leave it, before A5."""
    s = v1.model_copy(deep=True)
    s.version = 2
    s.sources.append(Source(source_id="U-02", title="User message: Quality lab result on 2 PCX-2609-B units",
                            origin="user_text", date="2026-11-22", category="incident_evidence",
                            time_relevance="current", reliability_note="Internal lab result reported by the user",
                            added_in_version=2))
    c = s.claim("C-001")
    c.change_history.append(ClaimChange(version=2, from_="unconfirmed", to="confirmed",
                                        reason="Quality: one PCX-2609-B unit shut down above the 75 °C threshold",
                                        source_ids=["U-02"]))
    c.status, c.evidence_strength, c.last_changed_version = "confirmed", "strong", 2
    c.source_ids = c.source_ids + ["U-02"]
    s.risk.previous_level, s.risk.level = "High", "Critical"
    s.risk.floors_applied = ["F1", "F2"]
    s.risk.reasons = s.risk.reasons + ["F2: hazardous defect confirmed in a market unit -> Critical"]
    act = s.action("ACT-001")
    act.status_history.append(act.status_history[-1].model_copy(update={
        "version": 2, "from_": "proposed", "to": "completed", "reason": "User: Quality retrieved and tested 2 units"}))
    act.status, act.result_evidence_source_ids = "completed", ["U-02"]
    retailer = s.action("ACT-003").model_copy(deep=True)
    retailer.action_id, retailer.title = "ACT-005", "Answer the DE retailer with factual guidance on PCX-100 stock"
    retailer.options_considered = []
    retailer.status_history = [retailer.status_history[0].model_copy(update={"version": 2, "reason": "DE retailer asked about stock"})]
    s.actions.append(retailer)
    s.changelog = s.changelog + [build_changelog_entry(v1, s)]
    s.report.narrative = {
        "executive_summary": "A defect is now confirmed in one PCX-2609-B unit [C-001, U-02]; risk rose to Critical (floor F2).",
        "situation": "Quality tested 2 returned units; one shut down above the threshold [C-001, U-02].",
        "changes_summary": "Risk rose from High to Critical because the defect was confirmed in a market unit (F2) [C-001, U-02]. "
                           "ACT-001 is completed; ACT-005 answers the DE retailer.",
    }
    return s


def make_v4_closed(v2: CaseState) -> CaseState:
    s = v2.model_copy(deep=True)
    s.version, s.status = 4, "closed"
    s.closure = Closure(remaining_risk="Medium (evidence confidence: medium)", open_actions=["ACT-004", "ACT-005"],
                        reopen_conditions=["A new smoke, fire or injury report involving PCX-100",
                                           "Quality finds a defect in batch PCX-2609-A samples"])
    s.changelog = s.changelog + [build_changelog_entry(v2, s).model_copy(update={"version": 4})]
    s.report.narrative = dict(s.report.narrative, closure_summary=(
        "The case is closed with Medium remaining risk; ACT-004 and ACT-005 stay open. Reopen on a new smoke report."))
    return s


def _risk(html: str) -> tuple[str, str]:
    """(level word, trend line) from the page-1 risk band."""
    word = re.search(r'<div class="level-word">(.*?)</div>', html).group(1)
    trend = re.search(r'<div class="trend trend-\w+">(.*?)</div>', html).group(1)
    return word, trend


def _between(html: str, start: str, end: str) -> str:
    return html.split(start, 1)[1].split(end, 1)[0]


# ---------------------------------------------------------------- version 2

def test_v2_state_is_valid_and_diff_entry_is_realistic(v1):
    v2 = CaseState.model_validate(make_v2(v1).model_dump())
    entry = v2.changelog[-1]
    assert (entry.version, entry.risk_from, entry.risk_to) == (2, "High", "Critical")
    assert entry.new_source_ids == ["U-02"]
    assert "C-001 unconfirmed → confirmed" in entry.claim_changes
    assert "ACT-001 proposed → completed" in entry.action_changes and "ACT-005 proposed" in entry.action_changes


def test_v2_report_shows_risk_change_and_all_changes(v1):
    html = render.render_html(make_v2(v1))
    assert _risk(html) == ("CRITICAL", "Escalated from High (v1)")
    assert "First assessment" not in html
    assert "7. Changes since v1" in html
    sec7 = _between(html, 'id="sec-7"', 'id="sec-8"')
    assert "Quality lab result on 2 PCX-2609-B units" in sec7          # new evidence, with its title
    assert "unconfirmed → confirmed: Quality: one PCX-2609-B unit shut down" in sec7  # with the reason
    assert 'href="#ref-C-001"' in sec7
    assert "proposed → completed: User: Quality retrieved and tested 2 units" in sec7
    assert 'href="#ref-ACT-005"' in sec7 and "new (proposed): DE retailer asked about stock" in sec7
    assert "Risk rose from High to Critical" in sec7                    # changes_summary is printed
    assert "<strong>Risk:</strong> High → Critical" in sec7


def test_v2_changes_summary_is_required(v1):
    """If the narrative for v2+ has no changes_summary, the one retry asks for it."""
    v2 = make_v2(v1).model_dump(mode="json")
    without = {"executive_summary": "Risk is Critical [C-001].", "situation": "A defect is confirmed [C-001, U-02]."}
    with_it = dict(without, changes_summary="Risk rose from High to Critical [C-001, U-02].")
    client = A5Fake(without, with_it)
    narrative, warnings = a5.write_narrative(v2, client=client, run_fact_check=False)
    assert len(client.calls) == 2 and "changes_summary is missing" in client.calls[1]["messages"][-1]["content"]
    assert narrative["changes_summary"] == with_it["changes_summary"] and warnings == []


# ---------------------------------------------------------------- close-out (version 4)

def test_closed_report_shows_closure_and_summary(v1):
    v4 = make_v4_closed(make_v2(v1))
    html = render.render_html(v4)
    assert "9. Case closure" in html and 'aria-label="Case closed"' in html  # section 9 + page-1 box
    sec9 = _between(html, 'id="sec-9"', "Appendices")
    assert "Medium (evidence confidence: medium)" in sec9                 # remaining risk
    assert "Answer the DE retailer" in sec9 and "ACT-004" in sec9         # open actions with titles
    assert "Quality finds a defect in batch PCX-2609-A samples" in sec9   # reopen conditions
    assert "The case is closed with Medium remaining risk" in sec9        # closure_summary


def test_closure_summary_is_required_when_closed(v1):
    v4 = make_v4_closed(make_v2(v1)).model_dump(mode="json")
    narrative = {k: v for k, v in v4["report"]["narrative"].items() if k != "closure_summary"}
    from src.report.checks import hard_problems
    assert any("closure_summary is missing" in p for p in hard_problems(narrative, v4))


# ---------------------------------------------------------------- page 1 cap

def _many_p1(v1: CaseState, n_actions=9, n_questions=6) -> CaseState:
    s = v1.model_copy(deep=True)
    base = s.action("ACT-001")
    s.actions = [base.model_copy(update={"action_id": f"ACT-{i:03d}", "title": f"P1 action number {i}"}) for i in range(1, n_actions + 1)]
    q = s.open_questions[0]
    s.open_questions = [q.model_copy(update={"question": f"Open question number {i}?"}) for i in range(1, n_questions + 1)]
    return s


def test_page1_glance_is_capped(v1):
    html = render.render_html(_many_p1(v1))
    glance = html.split('<div class="legend">')[0]  # page 1 ends with the reading guide
    assert glance.count("P1 action number") == 5
    assert "+ 4 more P1 actions → section 6" in glance and 'href="#sec-6"' in glance
    assert glance.count("Open question number") == 4
    assert "+ 2 more open questions → section 8" in glance
    assert html.count("P1 action number") >= 9  # all of them are still in section 6


def test_page1_with_nine_p1_actions_stays_on_page_1(v1, tmp_path):
    """Matteo: with many P1 actions the box jumped to page 2, leaving page 1 almost empty."""
    pytest.importorskip("playwright")
    import pymupdf
    pdf = render.render_pdf(_many_p1(v1), tmp_path / "report_v1.pdf")
    page1 = pymupdf.open(pdf)[0].get_text()
    assert "EXECUTIVE SUMMARY" in page1.upper() and "PRIORITY ACTIONS (P1)" in page1.upper()
    assert "+ 4 more P1 actions" in page1 and "+ 2 more open questions" in page1


# ---------------------------------------------------------------- whole S1 case offline: v1 -> v4

def _user_text(turn: int) -> str:
    text = (S1 / f"turn_{turn}.md").read_text(encoding="utf-8")
    return re.search(r"## User message\s*\n\s*> (.+?)\n\s*\n", text, re.S).group(1).replace("**", "").strip()


def test_s1_v1_to_v4_through_the_pipeline(tmp_cases):
    """Real A3 + A5 + renderer (fake Claude), stub A1/A2/A4; the four S1 user messages in one case."""
    plans = [
        {"new_actions": [dict(HOLD, focus_related=False),
                         dict(HOLD, title="Refer the smoke report to Quality and retrieve the unit", options_considered=[],
                              owner="Tom Weber (Customer Care)", approver="", focus_related=False, reason="KB-03")],
         "changes": [], "no_action_reasons": [],
         "stakeholders": [{"name": "Customers in DE", "type": "external", "acme_contact": "Tom Weber (Customer Care)"}]},
    ]
    a = pipeline.load_agents(use_stubs=True)
    a3_client, a5_client = A3Fake(*plans), A5Fake()
    a.a3 = lambda s, t: a3.run(s, t, client=a3_client)
    a.a5 = lambda s, t, p: a5.run(s, t, p, client=a5_client)
    a.render = render.render_pdf

    def narrative(version, closed=False):
        n = {"executive_summary": f"Summary of version {version}.", "situation": f"Situation in version {version}."}
        if version > 1:
            n["changes_summary"] = f"What changed in version {version}."
        if closed:
            n["closure_summary"] = "The case is closed; open actions and reopen conditions are listed."
        return n

    # v1
    a5_client.outputs += [narrative(1), NO_ISSUES]
    r1 = pipeline.run_turn(_user_text(1), agents=a)
    assert r1.error is None and r1.version == 1
    acts = {x.title: x.action_id for x in r1.state.actions}
    hold, sample = acts[HOLD["title"]], acts["Refer the smoke report to Quality and retrieve the unit"]
    case = r1.case_id

    # v2: lab result -> the sample action is completed (stub A1 registers no new source: cite U-01)
    a3_client.outputs.append({"new_actions": [], "stakeholders": [], "no_action_reasons": [], "changes": [
        {"action_id": sample, "new_status": "completed", "result_evidence_source_ids": ["U-01"], "reason": "User: Quality tested 2 units"}]})
    a5_client.outputs += [narrative(2), NO_ISSUES]
    r2 = pipeline.run_turn(_user_text(2), case_id=case, agents=a)
    assert r2.error is None and r2.version == 2

    # v3: hold done -> completed (not verified)
    a3_client.outputs.append({"new_actions": [], "stakeholders": [], "no_action_reasons": [], "changes": [
        {"action_id": hold, "new_status": "completed", "result_evidence_source_ids": ["U-01"], "reason": "User: the warehouse hold is done"}]})
    a5_client.outputs += [narrative(3), NO_ISSUES]
    r3 = pipeline.run_turn(_user_text(3), case_id=case, agents=a)
    assert r3.error is None and r3.version == 3

    # v4: hold verified effective + close
    a3_client.outputs.append({"new_actions": [], "stakeholders": [], "no_action_reasons": [], "changes": [
        {"action_id": hold, "new_status": "verified_effective", "result_evidence_source_ids": ["U-01"],
         "reason": "User: no new smoke or fire reports in the past 5 days"}]})
    a5_client.outputs += [narrative(4, closed=True), NO_ISSUES]
    r4 = pipeline.run_turn(_user_text(4), case_id=case, agents=a)
    assert r4.error is None and r4.version == 4 and "CLOSE" in r4.intents

    s4 = CaseState.model_validate_json((tmp_cases / case / "state_v4.json").read_text(encoding="utf-8"))
    assert s4.status == "closed" and s4.closure is not None
    h = s4.action(hold)
    assert [(x.version, x.to) for x in h.status_history] == [(1, "proposed"), (3, "completed"), (4, "verified_effective")]
    assert s4.action(sample).status == "completed"
    assert len(s4.actions) == 2                                   # updates, no duplicates
    assert s4.report.narrative["closure_summary"].startswith("The case is closed")
    assert all((tmp_cases / case / f"report_v{v}.pdf").read_bytes()[:5] == b"%PDF-" for v in (1, 2, 3, 4))
    html = render.render_html(s4)
    assert "9. Case closure" in html and "Verified effective" in html
    assert [e.version for e in s4.changelog] == [1, 2, 3, 4]


def test_s1_hold_left_in_progress_is_verified_at_close_d021(tmp_cases):
    """Live run 7 Dec (CASE-007): the batch hold was only in_progress at v3. At v4 the team says it is
    holding: A3 sets verified_effective in one step (D-021, session 7), the history records both
    steps, and the report shows them. No false "progress but no status changed" warning."""
    plans = [{"new_actions": [dict(HOLD, focus_related=False)], "changes": [], "no_action_reasons": [],
              "stakeholders": [{"name": "Customers in DE", "type": "external", "acme_contact": "Tom Weber (Customer Care)"}]}]
    a = pipeline.load_agents(use_stubs=True)
    a3_client, a5_client = A3Fake(*plans), A5Fake()
    a.a3 = lambda s, t: a3.run(s, t, client=a3_client)
    a.a5 = lambda s, t, p: a5.run(s, t, p, client=a5_client)
    a.render = render.render_pdf

    def narrative(v, closed=False):
        n = {"executive_summary": f"Summary {v}.", "situation": f"Situation {v}."}
        n.update({"changes_summary": f"Changes {v}."} if v > 1 else {})
        n.update({"closure_summary": "Closed; open actions and reopen conditions listed."} if closed else {})
        return n

    a5_client.outputs += [narrative(1), NO_ISSUES]
    r1 = pipeline.run_turn(_user_text(1), agents=a)
    case, hold = r1.case_id, r1.state.actions[0].action_id
    a3_client.outputs.append({"new_actions": [], "stakeholders": [], "no_action_reasons": [], "no_change_reason": "lab result only",
                              "changes": []})
    a5_client.outputs += [narrative(2), NO_ISSUES]
    assert pipeline.run_turn(_user_text(2), case_id=case, agents=a).error is None
    a3_client.outputs.append({"new_actions": [], "stakeholders": [], "no_action_reasons": [], "changes": [
        {"action_id": hold, "new_status": "in_progress", "result_evidence_source_ids": ["U-01"], "reason": "User: Luca is setting up the hold"}]})
    a5_client.outputs += [narrative(3), NO_ISSUES]
    assert pipeline.run_turn(_user_text(3), case_id=case, agents=a).error is None
    a3_client.outputs.append({"new_actions": [], "stakeholders": [], "no_action_reasons": [], "changes": [
        {"action_id": hold, "new_status": "verified_effective", "result_evidence_source_ids": ["U-01"],
         "reason": "User: the batch B hold is holding, no new smoke or fire reports in the past 5 days"}]})
    a5_client.outputs += [narrative(4, closed=True), NO_ISSUES]
    r4 = pipeline.run_turn(_user_text(4), case_id=case, agents=a)
    assert r4.error is None and r4.version == 4

    s4 = CaseState.model_validate_json((tmp_cases / case / "state_v4.json").read_text(encoding="utf-8"))
    h = s4.action(hold)
    assert h.status == "verified_effective"
    assert [(x.version, x.to) for x in h.status_history] == [(1, "proposed"), (3, "in_progress"), (4, "completed"), (4, "verified_effective")]
    assert not any("reports progress" in i.problem for i in s4.qa.issues if i.target == "A3")
    html = render.render_html(s4)
    sec7 = _between(html, 'id="sec-7"', 'id="sec-8"')  # "What changed", the ID is a link
    assert f'href="#ref-{hold}">{hold}</a> in_progress → completed: Completed (reported together with its result)' in sec7
    assert f'href="#ref-{hold}">{hold}</a> completed → verified_effective: User: the batch B hold is holding' in sec7
