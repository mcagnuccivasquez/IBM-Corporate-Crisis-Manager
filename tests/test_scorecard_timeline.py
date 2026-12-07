"""Evaluation scorecard (src/scorecard.py) and case timeline (src/ui/timeline.py): read-only views
over saved cases. Runs use stub agents in a temporary cases folder (no API calls)."""

from __future__ import annotations

import copy

import pytest

from src import pipeline, scorecard
from src.ui import timeline


@pytest.fixture(autouse=True)
def tmp_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("ACME_CASES_DIR", str(tmp_path))
    return tmp_path


def _stubs():
    return pipeline.load_agents(use_stubs=True)


def test_scenario_messages_are_read_from_the_turn_files():
    m = scorecard.scenario_messages()
    assert {k: len(v) for k, v in m.items()} == {"S1": 4, "S2": 2, "S3": 1}
    assert m["S1"][0].startswith("we just received a viral social media post")
    assert "**" not in m["S1"][0]  # markdown bold removed, so the app's text matches


def test_every_scenario_turn_has_checks():
    for name, msgs in scorecard.scenario_messages().items():
        for k in range(1, len(msgs) + 1):
            assert (name, k) in scorecard.CHECKS


def test_a_case_is_matched_to_its_scenario_and_turns(tmp_cases):
    msgs = scorecard.scenario_messages()
    # the user pasted S1 turn 1 from the .md file: bold markers and different spacing still match
    r1 = pipeline.run_turn("We just received a viral   social media post." + msgs["S1"][0][len("we just received a viral social media post."):]
                           .replace("smoked and melted", "**smoked and melted**"), agents=_stubs())
    run = scorecard.evaluate_case(tmp_cases / r1.case_id)
    assert run.scenario == "S1" and len(run.turns) == 1 and not run.complete
    assert [c.name for c in run.turns[0].checks] == ["Risk level", "Floor F1"]
    pipeline.run_turn(msgs["S1"][1], case_id=r1.case_id, agents=_stubs())
    run = scorecard.evaluate_case(tmp_cases / r1.case_id)
    assert [t.version for t in run.turns] == [1, 2] and run.total == 4 and not run.complete
    assert scorecard.all_runs(tmp_cases)[0].case_id == r1.case_id


def test_unrelated_case_is_not_a_scenario_run(tmp_cases):
    r = pipeline.run_turn("Customers report hot PCX-100 chargers", agents=_stubs())
    assert scorecard.evaluate_case(tmp_cases / r.case_id) is None
    assert scorecard.all_runs(tmp_cases) == []


def test_s3_checks_fail_on_a_hold_and_pass_without(tmp_cases):
    s = pipeline.run_turn("x", agents=_stubs()).state
    s.risk = s.risk.model_copy(update={"level": "Medium", "floors_applied": []})
    hold = [c for c in scorecard._s3_t1(s) if c.name == "No hold or recall"][0]
    assert not hold.passed  # the stub plan has a warehouse hold (ACT-002)
    s.actions = [a for a in s.actions if a.action_id != "ACT-002"]
    hold = [c for c in scorecard._s3_t1(s) if c.name == "No hold or recall"][0]
    assert hold.passed


def test_s1_close_checks_need_verified_hold_named_in_reasons(tmp_cases):
    s = pipeline.run_turn("x", agents=_stubs()).state
    s = copy.deepcopy(s)
    s.status = "closed"
    a = s.action("ACT-002")
    a.status = "verified_effective"
    s.risk = s.risk.model_copy(update={"level": "High", "reasons": ["F4: drop Critical→High allowed — ACT-002"]})
    checks = {c.name: c.passed for c in scorecard._s1_t4(s)}
    assert checks["Hold verified effective"] and checks["Drop justified (F4 names the action)"]
    s.risk = s.risk.model_copy(update={"reasons": []})
    assert not {c.name: c.passed for c in scorecard._s1_t4(s)}["Drop justified (F4 names the action)"]


def test_timeline_rows_and_action_grid(tmp_cases):
    r1 = pipeline.run_turn("Customers report hot PCX-100 chargers", agents=_stubs())

    def a3_hold_done(state, turn):
        out = pipeline.load_agents(use_stubs=True).a3(state, turn)
        from src.contracts import ActionStatusChange
        for a in out.actions:
            if a.action_id == "ACT-002":
                a.status_history.append(ActionStatusChange(version=state.version, from_=a.status, to="completed",
                                                           reason="Luca confirmed the hold is in place"))
                a.status = "completed"
        return out

    ag = _stubs()
    ag.a3 = a3_hold_done
    pipeline.run_turn("The hold is done", case_id=r1.case_id, agents=ag)
    states = timeline.versions(r1.case_id)
    rows = timeline.timeline_rows(states)
    assert [r["version"] for r in rows] == [1, 2]
    assert rows[0]["change"] == "first assessment" and rows[1]["message"] == "The hold is done"
    assert any("ACT-002" in m and "completed" in m for m in rows[1]["moves"])
    vs, grid = timeline.action_grid(states)
    assert vs == [1, 2]
    act2 = next(g for g in grid if g["action_id"] == "ACT-002")
    assert act2["cells"] == ["proposed", "completed"]
    timeline.risk_chart(rows).to_dict()  # the chart spec builds
