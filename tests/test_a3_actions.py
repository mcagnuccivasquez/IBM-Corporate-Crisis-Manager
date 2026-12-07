"""Tests for A3 Action Planner (src/agents/a3_actions.py).

Claude is faked at the client level (same pattern as tests/test_llm.py), so the real
llm.py retry logic runs: no network, no API key, no cost.
Case data: Alibek's S1 v1 fixture (tests/fixtures/state_v1_S1.json): 1 unconfirmed smoke
claim, 3 proposed actions (ACT-001 retrieve sample, ACT-002 holding statement, ACT-003
brief Legal), focus "PCX-100 overheating". Plans below simulate S1 turn 2.

Run: python -m pytest tests/test_a3_actions.py -v
"""

import copy
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import anthropic
import pytest

from src import pipeline
from src.agents import a3_actions as a3
from src.contracts import A3Output, CaseState, Source, TurnInput
from src.llm import LLMError

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "state_v1_S1.json"

TURN2 = TurnInput(intent="NEW_INFO", user_text=(
    "Quality just came back with results. They managed to retrieve 2 returned units from batch PCX-2609-B. "
    "One unit tested fine. The other shut down later than it should."))

HOLD = {
    "title": "Warehouse hold on batch PCX-2609-B (3,000 units, Frankfurt)",
    "what_it_does": "Stops new shipments of the batch with a confirmed defect while Quality tests more samples. "
                    "Batch B only is recommended because the defect was found there.",
    "owner": "Luca Ferri (Supply Chain)", "approver": "Elena Rossi (COO)",
    "timing": "within 24h", "priority": "P1", "focus_related": True,
    "domains": ["economic", "legal_regulatory"], "basis_source_ids": ["KB-12", "KB-13"],
    "expected_effect": "No further units of the suspect batch reach customers",
    "reason": "Defect confirmed in one PCX-2609-B unit",
    "options_considered": [
        {"option": "Hold batch PCX-2609-B only", "pros": "Targets the confirmed batch", "cons": "Batch A not covered", "chosen": True},
        {"option": "Hold batches PCX-2609-A and PCX-2609-B", "pros": "Covers both September batches",
         "cons": "Two hold setups (KB-12)", "chosen": False}],
}
FOCUS_ONLY = [{"action_id": i, "reason": "focus evaluated", "focus_related": True} for i in ("ACT-002", "ACT-003")]

# Session 4: the plan schema has every field required and nothing nullable (live API limit).
# Tests write short plans; full() fills the "none / unchanged" values like the real model must.
_NEW_DEFAULTS = {"approver": "", "focus_related": False, "domains": [], "options_considered": [], "basis_source_ids": [],
                 "expected_effect": "", "initial_status": "proposed", "result_evidence_source_ids": []}
_CHANGE_DEFAULTS = {"new_status": "unchanged", "result_evidence_source_ids": [], "title": "", "what_it_does": "",
                    "owner": "", "approver": "", "timing": "", "priority": "unchanged", "focus_related": "unchanged",
                    "domains": [], "options_considered": [], "basis_source_ids": [], "expected_effect": ""}


def _full_new(a):
    d = {**_NEW_DEFAULTS, **a}
    d["approver"] = d["approver"] or ""
    d["focus_related"] = bool(d["focus_related"])
    return d


def _full_change(c):
    d = {**_CHANGE_DEFAULTS, **c}
    if isinstance(d["focus_related"], bool) or d["focus_related"] is None:
        d["focus_related"] = {True: "true", False: "false", None: "unchanged"}[d["focus_related"]]
    d["new_status"] = d["new_status"] or "unchanged"
    return d


def _full_stakeholder(s):
    return {"name": s["name"], "type": s["type"], "interest": s.get("interest", ""), "impact": s.get("impact", ""),
            "acme_contact": s.get("acme_contact") or ""}


def full(p):
    return {"new_actions": [_full_new(a) for a in p.get("new_actions", [])],
            "changes": [_full_change(c) for c in p.get("changes", [])],
            "stakeholders": [_full_stakeholder(s) for s in p.get("stakeholders", [])],
            "no_action_reasons": list(p.get("no_action_reasons", [])),
            "no_change_reason": p.get("no_change_reason", "")}


def plan(new=(), changes=(), stakeholders=None, no_action=()):
    s = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return full({"new_actions": list(new), "changes": list(changes),
                 "stakeholders": s["stakeholders"] if stakeholders is None else stakeholders,
                 "no_action_reasons": list(no_action)})


GOOD = plan(new=[HOLD], changes=[
    {"action_id": "ACT-001", "new_status": "completed", "focus_related": True, "result_evidence_source_ids": ["U-02"],
     "reason": "User: Quality retrieved 2 units from PCX-2609-B and tested them"}, *FOCUS_ONLY])


# ---------------------------------------------------------------- fake Claude

def _response(text: str, stop_reason: str = "end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason, stop_details=None, model="claude-sonnet-5-5", _request_id="req_test",
        usage=SimpleNamespace(input_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=0, output_tokens=50),
    )


class FakeClient:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        response = _response(out if isinstance(out, str) else json.dumps(full(out)))

        class _Ctx:
            def __enter__(self_inner):
                return SimpleNamespace(get_final_message=lambda: response)

            def __exit__(self_inner, *exc):
                return False

        return _Ctx()


@pytest.fixture(autouse=True)
def tmp_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("ACME_CASES_DIR", str(tmp_path))
    monkeypatch.setenv("ACME_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("ACME_MODEL_LIGHT", "claude-haiku-5-5")
    return tmp_path


@pytest.fixture
def state():
    """S1 at the start of turn 2: the pipeline has bumped the version and A1 has registered the
    user's lab-result message as U-02 (A3 runs after A1)."""
    s = CaseState.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
    s.version = 2
    s.sources.append(Source(source_id="U-02", title="User message: Quality lab result on 2 PCX-2609-B units",
                            origin="user_text", date="2026-11-22", category="incident_evidence",
                            time_relevance="current", reliability_note="Internal lab result reported by the user",
                            added_in_version=2))
    return s


def build(p, state):
    parsed = a3.A3Plan.model_validate(full(p))
    actions, problems = a3.assemble(parsed, state)
    return parsed, actions, problems


def hard(p, state, turn=TURN2):
    parsed, actions, problems = build(p, state)
    return a3.hard_problems(parsed, state, actions, problems, turn)


def soft(p, state):
    parsed, actions, _ = build(p, state)
    return a3.soft_problems(parsed, state, actions)


# ---------------------------------------------------------------- code builds the records

def test_plan_schema_is_accepted_by_the_api():
    assert set(anthropic.transform_schema(a3.A3Plan)["properties"]) == {
        "new_actions", "changes", "stakeholders", "no_action_reasons", "no_change_reason"}


def _schema_nodes(node, path="root"):
    if isinstance(node, dict):
        yield path, node
        for k, v in node.items():
            yield from _schema_nodes(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _schema_nodes(v, f"{path}[{i}]")


def test_plan_schema_stays_small_enough_for_the_live_api():
    """Session 4 guard (Matteo): the live API rejected A3Plan as 'compiled grammar is too large'.
    Accepted shape: every object lists ALL its properties as required, and nothing is nullable."""
    schema = anthropic.transform_schema(a3.A3Plan)
    problems = []
    for path, node in _schema_nodes(schema):
        if "properties" in node and set(node.get("required", [])) != set(node["properties"]):
            problems.append(f"{path}: optional properties {sorted(set(node['properties']) - set(node.get('required', [])))}")
        if any(isinstance(alt, dict) and alt.get("type") == "null" for alt in node.get("anyOf", [])):
            problems.append(f"{path}: nullable (anyOf null)")
        if isinstance(node.get("type"), list) and "null" in node["type"]:
            problems.append(f"{path}: nullable (type list)")
    assert problems == []


def test_unchanged_sentinels_keep_the_action_as_it_is(state):
    """'' / [] / 'unchanged' in a change mean 'keep the current value'."""
    p = plan(changes=[{"action_id": "ACT-002", "reason": "nothing changes"}])
    _, actions, problems = build(p, state)
    old = state.action("ACT-002")
    assert problems == [] and actions[0].model_dump() == old.model_dump()


def test_sentinel_values_are_applied(state):
    p = plan(new=[dict(HOLD, approver="")], changes=[
        {"action_id": "ACT-002", "reason": "risk rose", "priority": "P2", "focus_related": "false",
         "timing": "this week", "domains": ["reputational"]}],
        stakeholders=[{"name": "Retailers", "type": "external", "interest": "", "impact": "", "acme_contact": ""}])
    parsed, actions, _ = build(p, state)
    new = next(a for a in actions if a.action_id == "ACT-004")
    act2 = next(a for a in actions if a.action_id == "ACT-002")
    assert new.approver is None  # "" -> no approver
    assert (act2.priority, act2.focus_related, act2.timing, act2.domains) == ("P2", False, "this week", ["reputational"])
    assert act2.owner == state.action("ACT-002").owner  # "" kept the owner
    assert a3.contract_stakeholders(parsed)[0].acme_contact is None  # "" -> None in the contract


def test_plan_with_a_missing_field_is_invalid():
    """The fake client must not hide schema problems: a plan without every field is rejected."""
    with pytest.raises(Exception):
        a3.A3Plan.model_validate({"new_actions": [], "changes": [{"action_id": "ACT-001", "reason": "x"}],
                                  "stakeholders": [], "no_action_reasons": []})


def test_empty_reason_is_reported(state):
    _, actions, problems = build(plan(new=[dict(HOLD, reason=" ")]), state)
    assert actions == [] and "needs a reason" in problems[0]


def test_new_action_gets_next_id_and_history_for_this_version(state):
    _, actions, problems = build(GOOD, state)
    new = next(a for a in actions if a.title.startswith("Warehouse hold"))
    assert problems == []
    assert new.action_id == "ACT-004"  # continues after ACT-001..003, never reused
    assert new.status == "proposed"
    assert [(h.version, h.from_, h.to) for h in new.status_history] == [(2, None, "proposed")]


def test_two_new_actions_get_consecutive_ids(state):
    second = dict(HOLD, title="Answer the DE retailer with factual guidance", options_considered=[],
                  owner="Luca Ferri (Supply Chain)")
    _, actions, _ = build(plan(new=[HOLD, second]), state)
    assert [a.action_id for a in actions] == ["ACT-004", "ACT-005"]


def test_status_change_appends_history_and_keeps_earlier_entries(state):
    _, actions, _ = build(GOOD, state)
    act1 = next(a for a in actions if a.action_id == "ACT-001")
    old = state.action("ACT-001")
    assert act1.status == "completed"
    assert pipeline._history_kept(old.status_history, act1.status_history)  # the merge rule A0 enforces
    assert (act1.status_history[-1].version, act1.status_history[-1].from_, act1.status_history[-1].to) == (2, "proposed", "completed")
    assert "Quality retrieved 2 units" in act1.status_history[-1].reason


def test_field_revision_without_status_change_keeps_its_reason(state):
    p = plan(changes=[{"action_id": "ACT-003", "reason": "F2 now triggered", "priority": "P1",
                       "what_it_does": "Legal assesses the authority notification obligation now that a defect is confirmed (F2).",
                       "focus_related": True}])
    _, actions, _ = build(p, state)
    old = state.action("ACT-003")
    assert actions[0].what_it_does.startswith("Legal assesses")
    # session 6: the revision is kept in the history with its reason; the status itself is unchanged
    assert actions[0].status == old.status
    assert actions[0].status_history[:-1] == old.status_history
    last = actions[0].status_history[-1]
    assert (last.version, last.from_, last.to) == (2, old.status, old.status)
    assert last.reason == "Revised (what_it_does): F2 now triggered"  # priority was already P1


def test_focus_only_change_is_not_a_revision(state):
    _, actions, _ = build(plan(changes=FOCUS_ONLY), state)
    assert all(a.status_history == state.action(a.action_id).status_history for a in actions)


def test_user_reported_done_action_starts_at_reported_status(state):
    done = dict(HOLD, title="Call the DE retailer", options_considered=[], initial_status="completed",
                reason="User: the DE retailer has been contacted")
    _, actions, _ = build(plan(new=[done]), state)
    assert actions[0].status == "completed"
    assert [(h.from_, h.to) for h in actions[0].status_history] == [(None, "completed")]


def test_new_action_can_never_start_as_verified():
    with pytest.raises(Exception):
        a3.A3Plan.model_validate(plan(new=[dict(HOLD, initial_status="verified_effective")]))


def test_unknown_action_id_and_double_change_are_reported(state):
    p = plan(changes=[{"action_id": "ACT-099", "reason": "x"},
                      {"action_id": "ACT-002", "reason": "a", "focus_related": True},
                      {"action_id": "ACT-002", "reason": "b", "focus_related": True}])
    _, actions, problems = build(p, state)
    assert any("ACT-099" in x and "not in the action register" in x for x in problems)
    assert any("ACT-002 is changed twice" in x for x in problems)
    assert [a.action_id for a in actions] == ["ACT-002"]


def test_verified_without_result_evidence_is_rejected(state):
    p = plan(changes=[{"action_id": "ACT-001", "new_status": "verified_effective", "reason": "User: works", "focus_related": True}])
    _, actions, problems = build(p, state)
    assert actions == [] and "needs result_evidence_source_ids" in problems[0]


def test_no_focus_means_focus_related_is_none(state):
    state.focus = None
    _, actions, _ = build(GOOD, state)
    assert all(a.focus_related is None for a in actions)


# ---------------------------------------------------------------- hard checks

def test_good_plan_has_no_hard_problems(state):
    assert hard(GOOD, state) == []


def test_owner_and_approver_must_be_on_contact_sheet(state):
    p = plan(new=[dict(HOLD, owner="John Smith (Logistics)", approver="Warehouse manager")], changes=FOCUS_ONLY + [
        {"action_id": "ACT-001", "reason": "focus", "focus_related": True}])
    problems = hard(p, state)
    assert any("owner 'John Smith (Logistics)' is not on the ACME contact sheet" in x for x in problems)
    assert any("approver 'Warehouse manager'" in x for x in problems)


def test_stakeholder_contact_must_be_on_contact_sheet(state):
    s = json.loads(FIXTURE.read_text(encoding="utf-8"))["stakeholders"]
    s[0]["acme_contact"] = "Someone Else"
    assert any("acme_contact 'Someone Else'" in x for x in hard(dict(GOOD, stakeholders=s), state))


def test_source_ids_must_exist(state):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["basis_source_ids"] = ["KB-12", "KB-99", "U-77"]
    problems = hard(p, state)
    assert any("basis_source_ids not found: KB-99, U-77" in x for x in problems)
    p = copy.deepcopy(GOOD)
    p["changes"][0]["result_evidence_source_ids"] = ["KB-03"]  # a KB file is not result evidence for this case
    assert any("result_evidence_source_ids must be registered evidence about this incident" in x and "KB-03" in x
               for x in hard(p, state))
    p["changes"][0]["result_evidence_source_ids"] = ["U-02"]  # this turn's user evidence is fine
    assert hard(p, state) == []


def test_duplicate_of_existing_action_is_rejected(state):
    """On an A4 revise run the first run's actions are already in the register."""
    dup = dict(HOLD, title="Publish holding statement on social media post!")  # = ACT-002's title
    problems = hard(plan(new=[dup], changes=GOOD["changes"]), state)
    assert any("already in the register as ACT-002" in x for x in problems)


def test_focus_related_required_for_every_live_action_when_focus_is_set(state):
    p = plan(new=[HOLD])  # existing ACT-001..003 have no focus_related yet and no change sets it
    problems = hard(p, state)
    assert any("set focus_related" in x and all(i in x for i in ("ACT-001", "ACT-002", "ACT-003")) for x in problems)
    assert not any("set focus_related" in x and "ACT-004" in x for x in problems)  # new actions always carry a bool


@pytest.mark.parametrize("text", [
    "DRAFT – requires approval by Anna Keller: all units were tested and the authorities have been notified.",
    "A remote firmware update will fix the PCX-100 charger.",
    "Ask R. Dubois for the unit.",
])
def test_banned_phrases_and_personal_data_in_drafts_are_hard(state, text):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["what_it_does"] = text
    assert hard(p, state)


@pytest.mark.parametrize("text", [  # session 3: KB-04, KB-09, scenario S2
    "Ask the customers to send their camera recordings to our support account.",
    "Request customers for their passwords so Security can check.",
    "DRAFT – requires approval by Anna Keller: your data is safe.",
    "No breach has occurred, so the case can be closed.",
    "No personal data was accessed.",
    "The account recovery proves that no earlier recording was viewed.",
])
def test_session3_banned_phrases_are_hard(state, text):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["what_it_does"] = text
    assert any("banned phrase" in x for x in hard(p, state))


@pytest.mark.parametrize("text", [
    "Do not ask customers to send passwords or camera recordings (KB-04).",
    "Do not tell customers their data is safe before Security has reviewed the logs.",
    "Legal decides; we cannot say that no breach occurred.",
])
def test_session3_negated_guidance_passes(state, text):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["what_it_does"] = text
    assert hard(p, state) == []


def test_status_change_needs_a_user_message_this_turn(state):
    silent = TurnInput(intent="NEW_INFO", user_text="", attachments=[])
    problems = hard(GOOD, state, silent)
    assert any("ACT-001: status set to 'completed' but the user reported nothing" in x for x in problems)
    # a new 'proposed' action is fine without a user message
    assert not any("ACT-004" in x and "reported nothing" in x for x in problems)
    # an attachment (e.g. a lab report PDF) counts as a user report
    assert hard(GOOD, state, TurnInput(intent="NEW_INFO", user_text="", attachments=["U-02"])) == []


def test_empty_what_it_does_is_hard(state):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["what_it_does"] = "  "
    assert any("ACT-004: title and what_it_does must not be empty" in x for x in hard(p, state))


def test_negated_guidance_in_draft_is_fine(state):
    # wording from Alibek's S1 fixture (ACT-002)
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["what_it_does"] = "Do not claim 'all units tested' or 'authorities contacted' (KB-10 restriction)."
    assert hard(p, state) == []


def test_negation_only_counts_close_to_the_phrase(state):
    """Deliberate trade-off: a 'not' far before the phrase does not cancel it, so a real false
    claim like this one is caught (a long negated sentence costs at most one retry)."""
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["what_it_does"] = "ACME has not seen further reports and the authorities have been notified."
    assert any("authorities contacted" in x for x in hard(p, state))


# ---------------------------------------------------------------- session 5: multi-turn S1 (Matteo)

def _with_hold(state):
    """state after GOOD was merged: the hold exists as ACT-004 (proposed in v2)."""
    _, actions, _ = build(GOOD, state)
    merged = state.model_copy(deep=True)
    by_id = {a.action_id: a for a in actions}
    merged.actions = [by_id.pop(a.action_id, a) for a in merged.actions] + list(by_id.values())
    return merged


def _next_turn(state, version, text, source_id):
    """Pipeline-like next turn: version bumped, A1 registered the user's message as a new source."""
    s = state.model_copy(deep=True)
    s.version = version
    s.turn_input = TurnInput(intent="ACTION_UPDATE", user_text=text)
    s.sources.append(Source(source_id=source_id, title=f"User message, turn {version}", origin="user_text",
                            category="incident_evidence", time_relevance="current", added_in_version=version))
    return s


@pytest.mark.parametrize("title, duplicate", [
    ("Hold batch PCX-2609-B", True),                                   # plain-words version of ACT-004
    ("Warehouse hold PCX-2609-B Frankfurt", True),
    ("Hold batch PCX-2609-A", False),                                  # the other batch is a different action
    ("Test batch PCX-2609-A samples", False),
    ("Publish a more substantive public statement", False),            # S1 turn 2 allows this as new
])
def test_near_duplicate_of_existing_action(state, title, duplicate):
    s = _with_hold(state)
    s.version = 3
    p = plan(new=[dict(HOLD, title=title, options_considered=[])])
    problems = hard(p, s, TurnInput(intent="NEW_INFO", user_text="x"))
    assert any("looks like ACT-004" in x for x in problems) is duplicate, problems


def test_dropped_action_is_not_a_duplicate_target(state):
    s = _with_hold(state)
    s.action("ACT-004").status = "dropped"
    s.action("ACT-004").status_history.append(s.action("ACT-004").status_history[-1].model_copy(update={"version": 2, "from_": "proposed", "to": "dropped"}))
    s.version = 3
    assert not any("looks like" in x for x in hard(plan(new=[dict(HOLD, title="Hold batch PCX-2609-B")]), s))


def test_status_change_must_cite_this_turns_source(state):
    p = copy.deepcopy(GOOD)
    p["changes"][0]["result_evidence_source_ids"] = ["U-01"]  # evidence from v1, not this turn's U-02
    assert any("cite this turn's evidence" in x and "U-02" in x for x in hard(p, state))


def test_without_a_new_source_any_registered_evidence_is_needed(state):
    state.sources = [s for s in state.sources if s.source_id != "U-02"]  # e.g. stub A1 registers nothing new
    p = copy.deepcopy(GOOD)
    p["changes"][0]["result_evidence_source_ids"] = []
    assert any("cite the evidence" in x for x in hard(p, state))
    p["changes"][0]["result_evidence_source_ids"] = ["U-01"]
    assert not any("cite" in x for x in hard(p, state))


def test_verified_only_after_completed_in_an_earlier_version(state):
    s3 = _next_turn(_with_hold(state), 3, "The warehouse hold on batch PCX-2609-B is done.", "U-03")
    jump = plan(changes=[{"action_id": "ACT-004", "new_status": "verified_effective", "result_evidence_source_ids": ["U-03"],
                          "reason": "User: hold done", "focus_related": True}])
    assert any("ACT-004: 'verified_effective' needs the action to be under way before this version" in x
               and "it was 'proposed'" in x for x in hard(jump, s3))


def test_s1_status_path_turn_3_completed_then_turn_4_verified(state):
    """Matteo's path: turn 3 hold + statement -> completed (not verified); turn 4 hold -> verified_effective."""
    s3 = _next_turn(_with_hold(state), 3, "The warehouse hold is done and the holding statement is live.", "U-03")
    turn3 = plan(changes=[
        {"action_id": "ACT-004", "new_status": "completed", "result_evidence_source_ids": ["U-03"], "reason": "User: hold done"},
        {"action_id": "ACT-002", "new_status": "completed", "result_evidence_source_ids": ["U-03"], "reason": "User: statement live"}])
    _, actions3, problems3 = build(turn3, s3)
    assert problems3 == [] and hard(turn3, s3, s3.turn_input) == []
    assert {a.action_id: a.status for a in actions3} == {"ACT-004": "completed", "ACT-002": "completed"}

    s4 = s3.model_copy(deep=True)
    done = {a.action_id: a for a in actions3}
    s4.actions = [done.get(a.action_id, a) for a in s4.actions]
    s4 = _next_turn(s4, 4, "The batch B hold is holding, no new smoke reports in 5 days. Please close the case.", "U-04")
    turn4 = plan(changes=[{"action_id": "ACT-004", "new_status": "verified_effective", "result_evidence_source_ids": ["U-04"],
                           "reason": "User: no new smoke or fire reports in the past 5 days"}])
    _, actions4, _ = build(turn4, s4)
    assert hard(turn4, s4, s4.turn_input) == []
    hold = actions4[0]
    assert hold.status == "verified_effective" and hold.result_evidence_source_ids == ["U-03", "U-04"]
    assert [(h.version, h.to) for h in hold.status_history] == [(2, "proposed"), (3, "completed"), (4, "verified_effective")]


# ---------------------------------------------------------------- session 7: D-020 / D-021 (live S1 run, CASE-007)

TURN3_TEXT = ("Update from the team: the warehouse hold on batch PCX-2609-B is done — Luca confirmed 3,000 units are now "
              "held in Frankfurt. The holding statement is live on social media and the DE retailer has been contacted.")
TURN4_TEXT = ("Lab has finished testing batch PCX-2609-A — all 5 samples are within spec. The batch B hold is holding, "
              "no new smoke or fire reports in the past 5 days, ticket heat complaints are back to baseline. Please close the case.")


def _team_turn(state, version, text, source_id):
    """D-020: A1 registers the crisis team's own update as a company record (origin user_text)."""
    s = state.model_copy(deep=True)
    s.version = version
    s.turn_input = TurnInput(intent="ACTION_UPDATE", user_text=text)
    s.sources.append(Source(source_id=source_id, title=f"Team update, turn {version}", origin="user_text",
                            category="company_record", time_relevance="current", added_in_version=version))
    return s


def _merge(state, p):
    """Like A0's merge_a3: the plan's actions replace the register entries."""
    _, actions, problems = build(p, state)
    assert problems == []
    merged = state.model_copy(deep=True)
    by_id = {a.action_id: a for a in actions}
    merged.actions = [by_id.pop(a.action_id, a) for a in merged.actions] + list(by_id.values())
    return merged


def _hold_in_progress_at_v3(state):
    """What the live run left: the batch-B hold moved to in_progress in v3."""
    s3 = _team_turn(_with_hold(state), 3, "Luca is setting up the hold in Frankfurt.", "U-03")
    return _merge(s3, plan(changes=[{"action_id": "ACT-004", "new_status": "in_progress", "result_evidence_source_ids": ["U-03"],
                                     "reason": "Team: Luca is setting up the hold"}]))


@pytest.mark.parametrize("reason, flagged", [
    ("Team: Luca confirmed 3,000 units are now held in Frankfurt", True),
    ("Team: the warehouse hold on batch PCX-2609-B is done", True),
    ("Team: the DE retailer has been contacted", True),
    ("Team: the holding statement is live on social media", True),
    ("Team: Luca is setting up the hold; it is not in place yet", False),
    ("Team: the hold is being set up in Frankfurt", False),
])
def test_d020_done_reported_as_in_progress_is_hard(state, reason, flagged):
    s3 = _team_turn(_with_hold(state), 3, TURN3_TEXT, "U-03")
    p = plan(changes=[{"action_id": "ACT-004", "new_status": "in_progress", "result_evidence_source_ids": ["U-03"], "reason": reason}])
    problems = [x for x in hard(p, s3, s3.turn_input) if "moved to 'in_progress', but the reason says it is done" in x]
    assert bool(problems) is flagged
    if flagged:
        assert "a hold that is in place is completed" in problems[0]


def test_d020_turn3_updates_become_completed_with_a_company_record(state):
    """v3 as expected: hold, statement and retailer reply completed, citing the team update (company record)."""
    s3 = _team_turn(_with_hold(state), 3, TURN3_TEXT, "U-03")
    p = plan(changes=[
        {"action_id": "ACT-004", "new_status": "completed", "result_evidence_source_ids": ["U-03"],
         "reason": "Team: Luca confirmed 3,000 units are now held in Frankfurt"},
        {"action_id": "ACT-002", "new_status": "completed", "result_evidence_source_ids": ["U-03"],
         "reason": "Team: the holding statement is live on social media"}])
    assert hard(p, s3, s3.turn_input) == []
    assert not any("reports progress" in w for w in soft(p, s3))


def test_d021_in_progress_hold_reported_working_is_verified_with_both_steps(state):
    """The live-run case: hold in_progress since v3; v4 'is holding, no new reports in 5 days'."""
    s4 = _team_turn(_hold_in_progress_at_v3(state), 4, TURN4_TEXT, "U-04")
    p = plan(changes=[{"action_id": "ACT-004", "new_status": "verified_effective", "result_evidence_source_ids": ["U-04"],
                       "reason": "Team: the batch B hold is holding, no new smoke or fire reports in the past 5 days"}])
    assert hard(p, s4, s4.turn_input) == []
    _, actions, _ = build(p, s4)
    kept, notes = a3.finalize(actions, s4)
    hold = kept[0]
    assert notes == [] and hold.status == "verified_effective" and "U-04" in hold.result_evidence_source_ids
    assert [(h.version, h.from_, h.to) for h in hold.status_history] == [
        (2, None, "proposed"), (3, "proposed", "in_progress"), (4, "in_progress", "completed"), (4, "completed", "verified_effective")]
    assert hold.status_history[2].reason.startswith("Completed (reported together with its result): Team: the batch B hold")


def test_d021_completed_hold_reported_working_is_verified_in_one_step(state):
    s3 = _team_turn(_with_hold(state), 3, TURN3_TEXT, "U-03")
    s3 = _merge(s3, plan(changes=[{"action_id": "ACT-004", "new_status": "completed", "result_evidence_source_ids": ["U-03"],
                                   "reason": "Team: 3,000 units are now held"}]))
    s4 = _team_turn(s3, 4, TURN4_TEXT, "U-04")
    p = plan(changes=[{"action_id": "ACT-004", "new_status": "verified_effective", "result_evidence_source_ids": ["U-04"],
                       "reason": "Team: the hold is holding"}])
    assert hard(p, s4, s4.turn_input) == []
    hold = build(p, s4)[1][0]
    assert [(h.version, h.to) for h in hold.status_history][-2:] == [(3, "completed"), (4, "verified_effective")]


@pytest.mark.parametrize("text", [
    "The batch B hold is holding.",
    "No new smoke or fire reports in the past 5 days.",
    "Ticket heat complaints are back to baseline.",
])
def test_d021_result_over_time_without_verification_is_hard(state, text):
    s4 = _team_turn(_hold_in_progress_at_v3(state), 4, text, "U-04")
    p = plan(changes=[{"action_id": "ACT-002", "reason": "focus evaluated", "focus_related": True}])
    problems = [x for x in hard(p, s4, s4.turn_input) if "no containment action became verified" in x]
    assert len(problems) == 1 and "ACT-004 'Warehouse hold on batch PCX-2609-B" in problems[0] and "(in_progress)" in problems[0]


def test_d021_check_is_quiet_without_a_result_over_time_or_a_candidate(state):
    s4 = _team_turn(_hold_in_progress_at_v3(state), 4, TURN3_TEXT, "U-04")  # turn-3 wording: no result over time
    p = plan(changes=[{"action_id": "ACT-002", "reason": "focus evaluated", "focus_related": True}])
    assert not any("no containment action became verified" in x for x in hard(p, s4, s4.turn_input))
    s3 = _team_turn(_with_hold(state), 3, TURN4_TEXT, "U-03")  # hold only proposed: nothing can be verified yet
    assert not any("no containment action became verified" in x for x in hard(p, s3, s3.turn_input))


def test_retry_turns_in_progress_into_completed(state):
    s3 = _team_turn(_with_hold(state), 3, TURN3_TEXT, "U-03")
    wrong = plan(changes=[{"action_id": "ACT-004", "new_status": "in_progress", "result_evidence_source_ids": ["U-03"],
                           "reason": "Team: Luca confirmed 3,000 units are now held in Frankfurt"}])
    right = plan(changes=[{"action_id": "ACT-004", "new_status": "completed", "result_evidence_source_ids": ["U-03"],
                           "reason": "Team: Luca confirmed 3,000 units are now held in Frankfurt"}])
    client = FakeClient(wrong, right)
    out = a3.run(s3, s3.turn_input, client=client)
    assert len(client.calls) == 2 and "D-020" in client.calls[1]["messages"][-1]["content"]
    assert [a.status for a in out.actions] == ["completed"]


def test_model_insisting_after_the_retry_keeps_its_plan_with_a_warning(state):
    s4 = _team_turn(_hold_in_progress_at_v3(state), 4, TURN4_TEXT, "U-04")
    unchanged = plan(changes=[{"action_id": "ACT-002", "new_status": "completed", "result_evidence_source_ids": ["U-04"],
                               "reason": "Team: statement done"}])
    out = a3.run(s4, s4.turn_input, client=FakeClient(unchanged, unchanged))
    assert [(a.action_id, a.status) for a in out.actions] == [("ACT-002", "completed")]
    assert any("no containment action became verified" in w for w in out.warnings)


def test_revise_run_sees_this_versions_moves_and_cannot_verify_them_again(state):
    """A4 revise: A3 runs again on a register that already holds its first run's changes."""
    s3 = _team_turn(_with_hold(state), 3, TURN3_TEXT, "U-03")
    first = _merge(s3, plan(changes=[{"action_id": "ACT-004", "new_status": "completed", "result_evidence_source_ids": ["U-03"],
                                      "reason": "Team: 3,000 units are now held"}]))
    again = plan(changes=[{"action_id": "ACT-002", "reason": "focus evaluated", "focus_related": True}])
    assert not any("reports progress" in w for w in soft(again, first))  # the false alarm of the live run
    jump = plan(changes=[{"action_id": "ACT-004", "new_status": "verified_effective", "result_evidence_source_ids": ["U-03"],
                          "reason": "Team: hold done"}])
    assert any("it was 'proposed'" in x for x in hard(jump, first, first.turn_input))
    kept, notes = a3.finalize(build(jump, first)[1], first)
    assert kept == [] and "not applied (not allowed)" in notes[0]


def test_handle_in_public_draft_is_hard_but_internal_is_fine(state):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["what_it_does"] = "Contact @lena_m privately to get the unit."  # internal: allowed (D-016)
    assert hard(p, state) == []
    p["new_actions"][0]["what_it_does"] = "DRAFT – requires approval by Anna Keller: Hi @lena_m, we are looking into it."
    assert any("social handle in a public draft (D-016): @lena_m" in x for x in hard(p, state))


def test_this_turns_sources_are_shown_to_the_model(state):
    client = FakeClient(GOOD)
    a3.plan_actions(state, TURN2, client=client)
    user = json.loads(client.calls[0]["messages"][0]["content"].split("\n\n", 1)[1])
    assert user["sources_registered_this_turn"] == ["U-02"]


# ---------------------------------------------------------------- soft checks

def test_more_than_seven_new_actions_is_warned(state):
    many = [dict(HOLD, title=f"Distinct action number {i} for batch PCX-2609-B review", options_considered=[]) for i in range(8)]
    assert any("8 new actions in one turn; aim for the 5-7" in x for x in soft(plan(new=many), state))


def test_reported_progress_without_status_change_is_warned(state):
    state.turn_input = TurnInput(intent="ACTION_UPDATE", user_text="The warehouse hold is done.")
    assert any("reports progress, but no action status changed" in x for x in soft(plan(changes=FOCUS_ONLY), state))
    assert not any("reports progress" in x for x in soft(GOOD, state))  # GOOD completes ACT-001

def test_good_plan_has_no_soft_warnings(state):
    assert soft(GOOD, state) == []


def test_missing_basis_and_effect_are_warned(state):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["basis_source_ids"] = []
    p["new_actions"][0]["expected_effect"] = ""
    warnings = soft(p, state)
    assert any("ACT-004: no basis_source_ids and not labelled" in x for x in warnings)
    assert any("ACT-004: expected_effect is empty" in x for x in warnings)
    p["new_actions"][0]["what_it_does"] += " ACME has no precedent for this (general knowledge)."
    assert not any("no basis_source_ids" in x for x in soft(p, state))


def test_major_decision_needs_two_options_one_chosen(state):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["options_considered"] = p["new_actions"][0]["options_considered"][:1]
    assert any("major decision needs >= 2 options" in x for x in soft(p, state))


def test_recall_needs_ceo_and_authority_needs_legal(state):
    recall = dict(HOLD, title="Recall batch PCX-2609-B from retailers", approver="Elena Rossi (COO)")
    notify = dict(HOLD, title="Notify the product-safety authority", owner="Elena Rossi (COO)",
                  approver="Elena Rossi (COO)", options_considered=HOLD["options_considered"])
    warnings = soft(plan(new=[recall, notify]), state)
    assert any("ACT-004" in x and "Daniel Moretti (CEO)" in x for x in warnings)
    assert any("ACT-005" in x and "Sophie Laurent" in x for x in warnings)


def test_high_domain_without_action_is_flagged_unless_explained(state):
    state.impacts.economic.severity, state.impacts.economic.likelihood, state.impacts.economic.score = 3, 3, 9
    for a in state.actions:
        a.domains = [d for d in a.domains if d != "economic"]
    p = plan(changes=FOCUS_ONLY + [{"action_id": "ACT-001", "reason": "focus", "focus_related": True}])
    assert any("economic impact is High/Critical" in x for x in soft(p, state))
    p["no_action_reasons"] = ["economic: no action, because the hold cost is covered by ACT-001"]
    warnings = soft(p, state)
    assert not any("economic impact is High/Critical" in x for x in warnings)
    assert "no action: economic: no action, because the hold cost is covered by ACT-001" in warnings


# ---------------------------------------------------------------- LLM call + retry (through llm.py)

def test_good_plan_one_call(state):
    client = FakeClient(GOOD)
    out, warnings = a3.plan_actions(state, TURN2, client=client)
    assert isinstance(out, A3Output) and len(client.calls) == 1 and warnings == []
    assert {a.action_id for a in out.actions} == {"ACT-001", "ACT-002", "ACT-003", "ACT-004"}
    assert len(out.stakeholders) == 5


def test_hard_problem_triggers_one_retry_with_the_problems(state):
    bad = copy.deepcopy(GOOD)
    bad["new_actions"][0]["owner"] = "John Smith (Logistics)"
    client = FakeClient(bad, GOOD)
    out, warnings = a3.plan_actions(state, TURN2, client=client)
    assert len(client.calls) == 2 and warnings == []
    assert "John Smith" in client.calls[1]["messages"][-1]["content"]


def test_still_wrong_after_retry_keeps_valid_parts_and_warns(state):
    bad = copy.deepcopy(GOOD)
    bad["changes"].append({"action_id": "ACT-099", "reason": "x"})
    out, warnings = a3.plan_actions(state, TURN2, client=FakeClient(bad, bad))
    assert "ACT-004" in {a.action_id for a in out.actions}
    assert any("ACT-099" in w for w in warnings)


def test_invalid_json_twice_raises_like_other_agents(state):
    with pytest.raises(LLMError):
        a3.plan_actions(state, TURN2, client=FakeClient("not json", "still not json"))


def test_request_settings_and_input(state):
    state.qa.issues = state.qa.issues + [
        state.qa.issues[0].model_copy(update={"target": "A3", "problem": "Hold has only one option", "resolved": False})
    ] if state.qa.issues else []
    client = FakeClient(GOOD)
    a3.plan_actions(state, TURN2, client=client)
    call = client.calls[0]
    assert call["model"] == "claude-sonnet-5-5" and call["output_config"]["effort"] == "high"
    assert "You are the Action Planner" in call["system"][1]["text"]
    user = call["messages"][0]["content"]
    assert "Quality just came back with results" in user and '"action_register"' in user
    if state.qa.issues:
        assert "Hold has only one option" in user


def test_run_logs_warnings(state, caplog):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["options_considered"] = []
    with caplog.at_level(logging.WARNING, logger="src.agents.a3_actions"):
        out = a3.run(state, TURN2, client=FakeClient(p))
    assert isinstance(out, A3Output)
    assert "major decision needs >= 2 options" in caplog.text
    assert any("major decision needs >= 2 options" in w for w in out.warnings)  # D-015


# ---------------------------------------------------------------- pipeline

def test_pipeline_picks_up_real_a3():
    assert pipeline.load_agents(use_stubs=False).used["a3"] == "src.agents.a3_actions.run"


def test_pipeline_two_turns_with_real_a3(tmp_cases):
    """Turn 1 proposes an action; turn 2 (user reports it approved) changes only its status."""
    first = {"new_actions": [dict(HOLD, focus_related=None, domains=["economic"])], "changes": [],
             "stakeholders": [{"name": "Retailers", "type": "external", "acme_contact": "Luca Ferri (Supply Chain)"}],
             "no_action_reasons": []}
    a = pipeline.load_agents(use_stubs=True)
    client = FakeClient(first)
    a.a3 = lambda s, t: a3.run(s, t, client=client)
    r1 = pipeline.run_turn("Customers in Germany report PCX-100 chargers getting hot", agents=a)
    assert r1.error is None
    s1 = CaseState.model_validate_json((tmp_cases / r1.case_id / "state_v1.json").read_text(encoding="utf-8"))
    hold = next(x for x in s1.actions if x.title.startswith("Warehouse hold"))

    evidence = next(s.source_id for s in s1.sources if s.source_id.startswith("U-"))  # stub A1 adds none in turn 2
    second = {"new_actions": [], "changes": [{"action_id": hold.action_id, "new_status": "approved",
                                              "result_evidence_source_ids": [evidence],
                                              "reason": "User: Elena approved the hold"}],
              "stakeholders": [], "no_action_reasons": []}
    client.outputs.append(second)
    r2 = pipeline.run_turn("Elena approved the hold.", case_id=r1.case_id, agents=a)
    assert r2.error is None and r2.version == 2
    s2 = CaseState.model_validate_json((tmp_cases / r1.case_id / "state_v2.json").read_text(encoding="utf-8"))
    hold2 = s2.action(hold.action_id)
    assert hold2.status == "approved"  # approved, not completed
    assert [(h.version, h.to) for h in hold2.status_history] == [(1, "proposed"), (2, "approved")]
    assert len(s2.actions) == len(s1.actions)  # nothing deleted, nothing duplicated
    assert [x.name for x in s2.stakeholders] == ["Retailers"]  # empty stakeholder list keeps the old map


# ---------------------------------------------------------------- session 6: production-quality brief

@pytest.mark.parametrize("old, new, ok", [
    ("proposed", "approved", True), ("proposed", "in_progress", True), ("proposed", "completed", True),
    ("proposed", "dropped", True), ("approved", "in_progress", True), ("approved", "completed", True),
    ("in_progress", "completed", True), ("completed", "verified_effective", True),
    ("completed", "verified_ineffective", True),
    ("completed", "proposed", False), ("completed", "dropped", False), ("approved", "proposed", False),
    ("in_progress", "approved", False), ("proposed", "verified_effective", False),
    ("verified_effective", "completed", False), ("verified_ineffective", "verified_effective", False),
    ("dropped", "approved", False),
])
def test_status_state_machine(old, new, ok):
    assert a3.transition_allowed(old, new) is ok


def test_backward_status_move_is_hard_and_reverted_after_retry(state):
    s = _with_hold(state)
    s.version = 3
    s.action("ACT-001").status = "completed"
    s.action("ACT-001").status_history.append(s.action("ACT-001").status_history[-1].model_copy(
        update={"version": 2, "from_": "proposed", "to": "completed"}))
    s.sources.append(Source(source_id="U-03", title="turn 3", origin="user_text", category="incident_evidence",
                            time_relevance="current", added_in_version=3))
    back = plan(changes=[{"action_id": "ACT-001", "new_status": "proposed", "result_evidence_source_ids": ["U-03"],
                          "reason": "re-opened", "focus_related": True}])
    turn = TurnInput(intent="NEW_INFO", user_text="Let's re-open the sample test")
    assert any("'completed' -> 'proposed' is not allowed" in x for x in hard(back, s, turn))
    out, warnings = a3.plan_actions(s, turn, client=FakeClient(back, back))
    assert "ACT-001" not in {a.action_id for a in out.actions}          # previous version kept
    assert any("not applied (not allowed)" in w for w in warnings)


def test_no_containment_when_no_current_claim_stands(state):
    """S3: an old TravelPlug post re-shared as new: no hold or recall (R18)."""
    for c in state.claims:
        c.status = "misleading"
        c.change_history.append(c.change_history[-1].model_copy(update={"version": 2, "from_": "unconfirmed", "to": "misleading"}))
    problems = hard(plan(new=[HOLD]), state)
    assert any("containment" in x and "without current evidence" in x for x in problems)
    clarify = dict(HOLD, title="Publish a factual clarification about the re-shared 2025 post", options_considered=[])
    assert not any("containment" in x for x in hard(plan(new=[clarify]), state))


def test_containment_allowed_with_an_unconfirmed_claim(state):
    assert not any("containment" in x for x in hard(GOOD, state))  # C-001 is unconfirmed


def test_coverage_high_needs_a_p1_action_and_medium_needs_one(state):
    for a in state.actions:
        a.domains = [d for d in a.domains if d != "legal_regulatory"]
        if "reputational" in a.domains:
            a.priority = "P2"
    warnings = soft(plan(changes=FOCUS_ONLY + [{"action_id": "ACT-001", "reason": "focus", "focus_related": True}]), state)
    assert any("legal_regulatory impact is High/Critical but no action covers it" in x for x in warnings)
    assert any("reputational impact is High/Critical but no P1 action covers it" in x for x in warnings)
    assert any("economic impact is Medium but no action covers it" in x for x in warnings) == \
        (not any("economic" in a.domains for a in state.actions))


def test_p1_on_an_informal_note_alone_is_warned(state):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["basis_source_ids"] = ["KB-10"]
    assert any("based only on an informal note" in x for x in soft(p, state))
    p["new_actions"][0]["basis_source_ids"] = ["KB-10", "KB-12"]
    assert not any("informal note" in x for x in soft(p, state))


def test_backlog_fix5_warnings(state):
    statement = dict(HOLD, title="Publish a holding statement on the social post", options_considered=HOLD["options_considered"],
                     what_it_does="Acknowledge the post publicly.", approver="Maya Chen (Quality)", timing="this week")
    warnings = soft(plan(new=[statement]), state)
    assert any("without a 'DRAFT" in x for x in warnings)
    assert any("should have Elena Rossi (COO) as approver" in x for x in warnings)
    assert any("P1 means now / within 24h, but timing is 'this week'" in x for x in warnings)


def test_empty_stakeholder_map_in_v1_is_warned(state):
    state.version, state.stakeholders = 1, []
    assert any("no stakeholder map in the first version" in x for x in soft(plan(new=[HOLD], stakeholders=[]), state))


def test_no_change_needs_a_reason(state):
    state.focus = None
    out, warnings = a3.plan_actions(state, TURN2, client=FakeClient(
        plan(no_action=[], stakeholders=[]) | {"no_change_reason": "The lab result does not affect the open actions."}))
    assert out.actions == [] and "no change: The lab result does not affect the open actions." in warnings
    _, warnings = a3.plan_actions(state, TURN2, client=FakeClient(plan(stakeholders=[])))
    assert any("no reason was given (no_change_reason)" in w for w in warnings)


def test_unknown_sources_are_removed_after_the_retry(state):
    p = copy.deepcopy(GOOD)
    p["new_actions"][0]["basis_source_ids"] = ["KB-12", "KB-99"]
    out, warnings = a3.plan_actions(state, TURN2, client=FakeClient(p, p))
    hold = next(a for a in out.actions if a.title.startswith("Warehouse hold"))
    assert hold.basis_source_ids == ["KB-12"]
    assert any("removed unknown source IDs KB-99" in w for w in warnings)


def test_run_never_crashes_the_version(state):
    """Session 6: on 24 Nov a timed-out A3 call failed the whole version. Now the previous plan stays."""
    out = a3.run(state, TURN2, client=FakeClient("not json", "still not json"))
    assert out.actions == [] and out.stakeholders == []
    assert out.warnings and "previous action plan is kept unchanged" in out.warnings[0]


def test_pipeline_turn_survives_an_a3_failure(tmp_cases):
    import anthropic, httpx2
    a = pipeline.load_agents(use_stubs=True)
    err = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com"))
    a.a3 = lambda s, t: a3.run(s, t, client=FakeClient(err))
    r = pipeline.run_turn("Customers in Germany report PCX-100 chargers getting hot", agents=a)
    assert r.error is None and r.version == 1                       # the version is still produced
    assert any(i.target == "A3" and "previous action plan is kept" in i.problem for i in r.state.qa.issues)
