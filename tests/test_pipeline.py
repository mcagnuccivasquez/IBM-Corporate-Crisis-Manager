"""Pipeline (A0) end to end with stub agents: covers the A0 spec §7 acceptance tests
that don't need a live LLM."""

import copy

import pytest

from src import pipeline
from src.agents import stubs
from src.contracts import A1Output, A4Output, A5Output, CaseState, ClaimChange
from src.llm import LLMOutputError

TEXT_V1 = "Customers in Germany report PCX-100 chargers getting hot; a post says one smoked"


@pytest.fixture(autouse=True)
def tmp_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("ACME_CASES_DIR", str(tmp_path))
    return tmp_path


def agents(**overrides):
    a = pipeline.load_agents(use_stubs=True)
    for k, v in overrides.items():
        setattr(a, k, v)
    return a


def test_new_case_creates_v1_state_and_pdf(tmp_cases, tmp_path):
    shot = tmp_path / "post.png"
    shot.write_bytes(b"\x89PNG fake")
    steps = []
    r = pipeline.run_turn(TEXT_V1, [shot], agents=agents(), on_step=steps.append)
    assert r.error is None and r.new_version and r.version == 1 and r.case_id == "CASE-001"
    d = tmp_cases / "CASE-001"
    state = CaseState.model_validate_json((d / "state_v1.json").read_text(encoding="utf-8"))
    assert (d / "report_v1.pdf").stat().st_size > 0
    assert (d / "inputs" / "post.png").exists()
    assert state.risk.level == "High" and state.changelog[-1].version == 1
    assert {"reputational", "economic", "legal_regulatory"} <= state.impacts.model_dump(exclude_none=True).keys()
    assert steps[0] == "A0 intent" and "A2 impacts (3 in parallel)" in steps and steps[-1] == "render PDF"
    assert "Report v1" in r.reply and "High" in r.reply


def test_question_turn_creates_no_new_version(tmp_cases):
    pipeline.run_turn(TEXT_V1, agents=agents())
    r = pipeline.run_turn("Why is the risk High?", case_id="CASE-001", agents=agents())
    assert r.intents == ["QUESTION"] and not r.new_version and r.version == 1
    assert sorted(p.name for p in (tmp_cases / "CASE-001").glob("state_v*.json")) == ["state_v1.json"]
    assert "High" in r.reply


def test_disproved_claim_survives_with_history_and_diff(tmp_cases):
    pipeline.run_turn(TEXT_V1, agents=agents())

    def a1_disprove(state, turn):
        c = copy.deepcopy(state.claim("C-002"))
        c.change_history.append(ClaimChange(version=2, from_="unconfirmed", to="disproved",
                                            reason="Lab test of the returned unit found no fault", source_ids=["U-04"]))
        c.status, c.last_changed_version = "disproved", 2
        new_src = {"source_id": "U-04", "title": "Quality lab report", "origin": "user_upload", "category": "company_record",
                   "time_relevance": "current", "added_in_version": 2}
        return A1Output.model_validate({"sources": [new_src], "claims": [c.model_dump()]})  # C-001, C-003 omitted

    r = pipeline.run_turn("Quality tested the unit: no fault", case_id="CASE-001", agents=agents(a1=a1_disprove))
    assert r.error is None and r.version == 2
    s = r.state
    assert [c.claim_id for c in s.claims] == ["C-001", "C-002", "C-003"]  # nothing deleted
    c2 = s.claim("C-002")
    assert c2.status == "disproved" and len(c2.change_history) == 2
    assert "C-002 unconfirmed → disproved" in s.changelog[-1].claim_changes
    assert s.changelog[-1].new_source_ids == ["U-04"]
    assert [e.version for e in s.changelog] == [1, 2]


def test_history_rewrite_is_rejected_by_merge_rule():
    pipeline.run_turn(TEXT_V1, agents=agents())

    def a1_rewrite(state, turn):
        c = copy.deepcopy(state.claim("C-002"))
        c.change_history = [ClaimChange(version=2, to="confirmed", reason="rewritten", source_ids=["U-02"])]
        c.status = "confirmed"
        return A1Output(claims=[c])

    r = pipeline.run_turn("more info", case_id="CASE-001", agents=agents(a1=a1_rewrite))
    assert r.state.claim("C-002").status == "unconfirmed"  # old claim kept
    assert any(i.item_id == "C-002" and "Merge rule" in i.problem for i in r.state.qa.issues)


def test_merge_sets_added_in_version_not_a1():
    """A3 finds this turn's evidence by added_in_version, so A0 sets it: new = this version, old = unchanged."""
    v1 = pipeline.run_turn(TEXT_V1, agents=agents()).state
    first_added = {s.source_id: s.added_in_version for s in v1.sources}

    def a1_wrong_versions(state, turn):
        old = state.sources[0].model_copy(update={"added_in_version": 2})  # model "re-adds" an old source
        new = {"source_id": "U-09", "title": "Lab report", "origin": "user_upload", "category": "company_record",
               "time_relevance": "current", "added_in_version": 1}  # model writes the wrong version
        return A1Output.model_validate({"sources": [old.model_dump(), new]})

    s = pipeline.run_turn("lab report attached", case_id="CASE-001", agents=agents(a1=a1_wrong_versions)).state
    got = {x.source_id: x.added_in_version for x in s.sources}
    assert got["U-09"] == 2
    assert {k: got[k] for k in first_added} == first_added


def test_a4_reviews_this_versions_draft_not_the_previous_report():
    """A4 runs before the diff and A5: it must not see v1's report/QA/outlook as if they were v2's
    (live S1 run: false blocking G2 'stale narrative' + M6 'no changelog entry', REVISE every turn)."""
    pipeline.run_turn(TEXT_V1, agents=agents())
    seen: list[CaseState] = []

    def a4_spy(state, turn):
        seen.append(state)
        return stubs.a4(state, turn)

    r = pipeline.run_turn("more info", case_id="CASE-001", agents=agents(a4=a4_spy))
    v = seen[0]
    assert v.version == 2 and v.report is None and v.qa is None and v.outlook is None
    assert [e.version for e in v.changelog] == [1, 2]
    assert v.changelog[-1].summary == pipeline.A4_CHANGELOG_NOTE and v.changelog[-1].risk_from == "High"
    assert r.state.report is not None and r.state.qa is not None  # the real state keeps them
    assert r.state.changelog[-1].summary != pipeline.A4_CHANGELOG_NOTE  # A5 writes the real summary


def test_risk_counts_a3_verified_effective_in_the_same_turn():
    """D-021 / F4: the risk engine runs before A3, so A0 recomputes it after A3. Otherwise a hold
    that A3 marks verified_effective this turn can't justify the drop (S1 v4 closed at Critical)."""
    from src.risk import compute_risk
    from src.contracts import ActionStatusChange
    v1 = pipeline.run_turn(TEXT_V1, agents=agents(risk=compute_risk)).state
    assert v1.risk.level == "High"

    def a1_team_update(state, turn):
        src = {"source_id": "U-09", "title": "Team update: hold holding, no new reports in 5 days",
               "origin": "user_text", "category": "company_record", "time_relevance": "current",
               "added_in_version": 2}
        return A1Output.model_validate({"sources": [src]})

    def a2_contained(state, turn, domain):
        d = stubs.a2(state, turn, domain)
        return d.model_copy(update={"severity": 2, "likelihood": 2, "score": 4, "floor_triggers": []})

    def a3_verify(state, turn):
        a = copy.deepcopy(state.action("ACT-002"))
        a.status_history.append(ActionStatusChange(version=2, from_=a.status, to="verified_effective",
                                                   reason="Hold holding, no new reports in 5 days"))
        a.status, a.result_evidence_source_ids = "verified_effective", ["U-09"]
        return pipeline.A3Output(actions=[a])

    r = pipeline.run_turn("The hold is holding; no new reports in 5 days", case_id="CASE-001",
                          agents=agents(risk=compute_risk, a1=a1_team_update, a2=a2_contained, a3=a3_verify))
    assert r.error is None
    assert r.state.risk.level == "Medium"
    assert any("drop High→Medium allowed" in x and "ACT-002" in x for x in r.state.risk.reasons)


def _d021_state(f2_in=("economic",), hold_status="verified_effective", title=None):
    """State v1 from stubs, with F2 flagged in `f2_in` and ACT-002 (warehouse hold) at `hold_status`."""
    s = pipeline.run_turn(TEXT_V1, agents=agents()).state.model_copy(deep=True)
    for d in pipeline.DOMAINS:
        x = getattr(s.impacts, d)
        trig = [f for f in x.floor_triggers if f != "F2"] + (["F2"] if d in f2_in else [])
        setattr(s.impacts, d, x.model_copy(update={"floor_triggers": trig}))
    a = s.action("ACT-002")
    a.status = hold_status
    if title:
        a.title = title
    return s


def test_d021_lifts_leftover_f2_when_hold_verified_and_two_lenses_lift():
    """Live S1 CASE-012 v4: hold verified_effective, reputational + legal lift F2, economic keeps it."""
    from src.risk import compute_risk
    s = _d021_state()
    view, why = pipeline.d021_risk_view(s)
    assert why and "ACT-002" in why and "2 of 3" in why and "economic" in why
    assert "F2" not in view.impacts.economic.floor_triggers
    assert "F2" in s.impacts.economic.floor_triggers  # the stored assessment is not rewritten
    assert compute_risk(view).level != "Critical"


@pytest.mark.parametrize("kw", [
    dict(hold_status="completed"),                          # hold in place but not verified yet (S1 turn 3)
    dict(f2_in=("economic", "legal_regulatory")),           # only 1 of 3 lenses lifts F2
    dict(f2_in=pipeline.DOMAINS),                           # nobody lifts (e.g. injury or authority contact)
    dict(title="Private follow-up with the poster"),        # verified action is not a containment measure
])
def test_d021_does_not_lift_f2_otherwise(kw):
    from src.risk import compute_risk
    s = _d021_state(**kw)
    view, why = pipeline.d021_risk_view(s)
    assert why is None and view is s
    assert compute_risk(view).level == "Critical"


def test_d021_reason_reaches_the_stored_risk(monkeypatch):
    """run_turn passes the lifted view to the risk engine and records the D-021 reason line."""
    from src.risk import compute_risk
    seen = {}

    def a2_f2_economic(state, turn, domain):
        d = stubs.a2(state, turn, domain)
        return d.model_copy(update={"floor_triggers": ["F1", "F2"] if domain == "economic" else ["F1"]})

    def a3_verify_hold(state, turn):
        out = stubs.a3(state, turn)
        for a in out.actions:
            if a.action_id == "ACT-002":
                from src.contracts import ActionStatusChange
                a.status_history.append(ActionStatusChange(version=state.version, from_=a.status,
                                                           to="verified_effective", reason="Hold holding"))
                a.status, a.result_evidence_source_ids = "verified_effective", [state.sources[0].source_id]
        return out

    def risk_spy(state, prev=None):
        seen["econ"] = list(state.impacts.economic.floor_triggers)
        return compute_risk(state, prev)

    r = pipeline.run_turn(TEXT_V1, agents=agents(a2=a2_f2_economic, a3=a3_verify_hold, risk=risk_spy))
    assert r.error is None
    assert "F2" not in seen["econ"]
    assert any(x.startswith("D-021: F2 lifted") for x in r.state.risk.reasons)
    assert r.state.risk.level == "High"


def test_a3_warnings_become_non_blocking_qa_issues():
    """D-015: A3Output.warnings -> QAIssue(target="A3", blocking=False) in the state."""
    def a3_warn(state, turn):
        out = stubs.a3(state, turn)
        out.warnings = ["reputational impact is High/Critical but no action covers it"]
        return out

    r = pipeline.run_turn(TEXT_V1, agents=agents(a3=a3_warn))
    hits = [i for i in r.state.qa.issues if i.target == "A3" and "no action covers it" in i.problem]
    assert r.error is None and len(hits) == 1 and not hits[0].blocking


def test_a3_warnings_only_from_latest_run_after_revise():
    """If A4 sends A3 back once, the first run's warnings are dropped (D-015)."""
    calls = {"a3": 0, "a4": 0}

    def a3_counted(state, turn):
        calls["a3"] += 1
        out = stubs.a3(state, turn)
        out.warnings = [f"warning from A3 run {calls['a3']}"]
        return out

    def a4_revise_once(state, turn):
        calls["a4"] += 1
        out = stubs.a4(state, turn)
        if calls["a4"] == 1:
            out.qa.verdict = "REVISE"
            out.qa.issues = [i.model_copy(update={"blocking": False}) for i in out.qa.issues] + [
                out.qa.issues[0].model_copy(update={"target": "A3", "item_id": None, "blocking": True,
                                                    "problem": "fix the plan"})]
        return out

    r = pipeline.run_turn(TEXT_V1, agents=agents(a3=a3_counted, a4=a4_revise_once))
    problems = [i.problem for i in r.state.qa.issues if i.target == "A3"]
    assert r.error is None and calls["a3"] == 2
    assert "warning from A3 run 2" in problems and "warning from A3 run 1" not in problems


def test_a1_revise_gets_file_paths_not_source_ids(tmp_cases, tmp_path):
    """Live S1 CASE-013: A4 sent A1 back on a turn with an image; A1's second run got 'U-01'
    (the ID that replaced the path after its first run) and failed with FileNotFoundError."""
    img = tmp_path / "pcx100_smoke_post.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    seen, calls = [], {"a4": 0}

    def a1_paths(state, turn):
        seen.append(list(turn.attachments))
        out = stubs.a1(state, turn)
        src = {"source_id": "U-09", "title": "Screenshot of the post", "origin": "user_upload",
               "file": turn.attachments[0], "category": "incident_evidence", "time_relevance": "current",
               "added_in_version": state.version}
        return out.model_copy(update={"sources": [*out.sources, A1Output.model_validate({"sources": [src]}).sources[0]]})

    def a4_revise_a1_once(state, turn):
        calls["a4"] += 1
        out = stubs.a4(state, turn)
        if calls["a4"] == 1:
            out.qa.verdict = "REVISE"
            out.qa.issues = [i.model_copy(update={"blocking": False}) for i in out.qa.issues] + [
                out.qa.issues[0].model_copy(update={"target": "A1", "item_id": None, "blocking": True,
                                                    "problem": "fix the evidence"})]
        return out

    r = pipeline.run_turn(TEXT_V1, [img], agents=agents(a1=a1_paths, a4=a4_revise_a1_once))
    assert r.error is None and len(seen) == 2
    assert seen[0] == seen[1] and seen[1][0].endswith("pcx100_smoke_post.png")


def test_mutated_invalid_agent_output_is_caught():
    """An agent that edits a model after creation bypasses validators; the pipeline re-validates."""
    def a1_sloppy(state, turn):
        c = copy.deepcopy(state.claim("C-002"))
        c.status = "confirmed"  # no change_history entry -> contract violation
        return {"claims": [c.model_dump()]}

    pipeline.run_turn(TEXT_V1, agents=agents())
    r = pipeline.run_turn("more info", case_id="CASE-001", agents=agents(a1=a1_sloppy))
    assert r.error and r.error.startswith("A1 evidence: ValidationError") and not r.new_version


def test_failing_agent_gives_clear_error_and_saves_nothing(tmp_cases):
    def a3_broken(state, turn):
        raise LLMOutputError("A3", "output invalid after one retry: actions.0.owner: Field required", "{}", ["actions.0.owner"])

    r = pipeline.run_turn(TEXT_V1, agents=agents(a3=a3_broken))
    assert r.error.startswith("A3 actions: LLMOutputError") and not r.new_version
    assert "failed at step" in r.reply
    assert not list(tmp_cases.glob("CASE-*/state_v*.json"))


def test_close_turn_sets_closure():
    pipeline.run_turn(TEXT_V1, agents=agents())
    r = pipeline.run_turn("We can stop here, close the case", case_id="CASE-001", agents=agents())
    s = r.state
    assert "CLOSE" in r.intents and s.status == "closed" and s.version == 2
    assert s.closure.open_actions == ["ACT-001", "ACT-002"]
    assert s.closure.reopen_conditions and s.closure.remaining_risk.startswith("High")


def test_revise_loop_runs_target_once():
    calls = {"a3": 0, "a4": 0}

    def a3_counting(state, turn):
        calls["a3"] += 1
        return stubs.a3(state, turn)

    def a4_always_revise(state, turn):
        calls["a4"] += 1
        out = stubs.a4(state, turn)
        return A4Output(qa={"verdict": "REVISE", "issues": [{"target": "A3", "item_id": "ACT-002", "problem": "No CEO approval for remedy", "blocking": True}]},
                        outlook=out.outlook)

    r = pipeline.run_turn(TEXT_V1, agents=agents(a3=a3_counting, a4=a4_always_revise))
    assert r.error is None
    assert calls == {"a3": 2, "a4": 2}  # one revise, never a loop
    assert r.state.qa.verdict == "REVISE" and r.state.qa.issues[0].blocking  # unresolved -> QA notes
    assert "QA notes" in r.reply


def test_focus_only_turn_is_stored_and_applied_next_version():
    pipeline.run_turn(TEXT_V1, agents=agents())
    r = pipeline.run_turn("Focus on the legal side", case_id="CASE-001", agents=agents())
    assert r.intents == ["SET_FOCUS"] and not r.new_version
    r2 = pipeline.run_turn("New post from a retailer", case_id="CASE-001", agents=agents())
    assert r2.state.focus == "the legal side"
    assert r2.state.risk.level == "High"  # focus never changes the score


def test_registry_falls_back_to_stubs_until_real_modules_exist():
    a = pipeline.load_agents(use_stubs=False)
    for slot in ("a1", "a2", "a3", "a4", "a5", "render"):
        assert a.used[slot] in ("stub", f"{pipeline.REAL_AGENTS[slot][0]}.{pipeline.REAL_AGENTS[slot][1]}")
    assert a.used["classify"] == "llm"


def test_a5_narrative_warnings_reach_the_saved_state(tmp_cases):
    def a5_with_warnings(state, turn, prev):
        return A5Output(narrative={"executive_summary": "x", "situation": "y"}, changes_summary="z",
                        narrative_warnings=["situation: number 7,000 not found in the case data"])

    r = pipeline.run_turn(TEXT_V1, agents=agents(a5=a5_with_warnings))
    saved = CaseState.model_validate_json((tmp_cases / "CASE-001" / "state_v1.json").read_text(encoding="utf-8"))
    assert saved.report.narrative_warnings == ["situation: number 7,000 not found in the case data"]
    assert saved.report.narrative == {"executive_summary": "x", "situation": "y"}


def test_acme_stub_agents_forces_selected_slots(monkeypatch):
    monkeypatch.setenv("ACME_STUB_AGENTS", " A1, risk ,classify")
    a = pipeline.load_agents(use_stubs=False)
    assert a.a1 is stubs.a1 and a.used["a1"] == pipeline.FORCED_STUB_LABEL
    assert a.risk is stubs.risk and a.used["risk"] == pipeline.FORCED_STUB_LABEL
    assert a.classify is stubs.classify_intent and a.used["classify"] == pipeline.FORCED_STUB_LABEL
    assert a.used["answer"] == "llm"  # not listed -> real
    for slot in ("a2", "a3", "a4", "a5", "render"):  # not listed -> real module if it exists
        assert not a.used[slot].startswith("stub (")


def test_acme_stub_agents_unknown_name_is_ignored(monkeypatch, caplog):
    monkeypatch.setenv("ACME_STUB_AGENTS", "a1,a9")
    a = pipeline.load_agents(use_stubs=False)
    assert a.used["a1"] == pipeline.FORCED_STUB_LABEL
    assert "a9" in caplog.text


def test_forced_stub_runs_a_full_turn(monkeypatch):
    """With every slot forced, a turn runs end to end exactly like use_stubs=True."""
    monkeypatch.setenv("ACME_STUB_AGENTS", ",".join(pipeline.ALL_SLOTS))
    r = pipeline.run_turn(TEXT_V1, agents=pipeline.load_agents(use_stubs=False))
    assert r.error is None and r.version == 1
    assert set(r.agents_used.values()) == {pipeline.FORCED_STUB_LABEL}


def test_stub_intents():
    assert stubs.classify_intent("Why is the risk High?", False)["intents"] == ["QUESTION"]
    assert stubs.classify_intent("Why?", True)["intents"] == ["NEW_INFO"]
    assert "CLOSE" in stubs.classify_intent("ok, close the case", False)["intents"]
    assert stubs.classify_intent("A new article appeared", False)["intents"] == ["NEW_INFO"]


# ---------------------------------------------------------------------------
# Stop button (run_turn(cancel=...))
# ---------------------------------------------------------------------------

def test_stop_during_a2_on_a_new_case_saves_nothing(tmp_cases):
    """Stop while the three A2 lenses run (in threads): the signal reaches them, nothing is
    saved, and the new case's folder is removed so the next case keeps the number."""
    import threading

    from src import llm
    stop = threading.Event()

    def a2_then_stop(state, turn, domain):
        stop.set()
        llm.check_cancel()  # what the streaming loop does on its next event
        raise AssertionError("not reached")

    steps = []
    r = pipeline.run_turn(TEXT_V1, agents=agents(a2=a2_then_stop), on_step=steps.append, cancel=stop)
    assert r.cancelled and not r.new_version and r.error is None and r.case_id is None
    assert "stopped" in r.reply.lower()
    assert "A2 impacts (3 in parallel)" in steps and "A3 actions" not in steps
    assert not (tmp_cases / "CASE-001").exists()
    assert pipeline.run_turn(TEXT_V1, agents=agents()).case_id == "CASE-001"


def test_stop_on_an_existing_case_keeps_its_versions(tmp_cases):
    import threading
    pipeline.run_turn(TEXT_V1, agents=agents())
    stop = threading.Event()

    def a3_swallowing(state, turn):
        stop.set()
        try:  # an agent's broad fallback must not swallow the Stop
            from src import llm
            llm.check_cancel()
        except Exception:  # noqa: BLE001
            raise AssertionError("TurnCancelled was caught as an Exception")
        return stubs.a3(state, turn)

    r = pipeline.run_turn("Lab: batch A within spec", case_id="CASE-001",
                          agents=agents(a3=a3_swallowing), cancel=stop)
    assert r.cancelled and r.case_id == "CASE-001" and r.version == 1
    assert sorted(p.name for p in (tmp_cases / "CASE-001").glob("state_v*.json")) == ["state_v1.json"]


def test_a_signal_that_is_never_set_changes_nothing(tmp_cases):
    import threading
    r = pipeline.run_turn(TEXT_V1, agents=agents(), cancel=threading.Event())
    assert r.new_version and not r.cancelled


def test_a2_revise_compares_with_the_previous_version_not_its_own_draft(tmp_cases):
    """CASE-001 via Orchestrate: A4 sent A2 back on a v1; the second A2 run read its own first
    draft as "the previous assessment" and wrote "Likelihood raised from 2 to 3" on a v1."""
    seen = []  # what each A2 call sees as the previous reputational assessment

    def a2_spy(state, turn, domain):
        if domain == "reputational":
            prev_block = state.impacts.reputational
            seen.append((state.version, prev_block.likelihood if prev_block else None))
        out = stubs.a2(state, turn, domain)
        return out.model_copy(update={"likelihood": 3, "score": out.severity * 3}) if state.version == 2 else out

    calls = {"a4": 0}

    def a4_revise_a2_once(state, turn):
        calls["a4"] += 1
        out = stubs.a4(state, turn)
        if calls["a4"] in (1, 3):  # first A4 run of v1 and of v2
            out.qa.verdict = "REVISE"
            out.qa.issues = [i.model_copy(update={"blocking": False}) for i in out.qa.issues] + [
                out.qa.issues[0].model_copy(update={"target": "A2a", "item_id": None, "blocking": True,
                                                    "problem": "rescore"})]
        return out

    a = agents(a2=a2_spy, a4=a4_revise_a2_once)
    r1 = pipeline.run_turn(TEXT_V1, agents=a)
    v1_likelihood = pipeline.load_state(r1.case_id, 1).impacts.reputational.likelihood
    pipeline.run_turn("Lab: one sample of batch B shut down late", case_id=r1.case_id, agents=a)
    assert seen == [(1, None), (1, None), (2, v1_likelihood), (2, v1_likelihood)]
