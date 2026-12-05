"""OPTIONAL live tests for A3 against the real Claude API (session 6). They cost money, so they
only run when you ask for them explicitly:

    ACME_LIVE_TESTS=1 python -m pytest tests/test_a3_live.py -v -s

(needs ANTHROPIC_API_KEY in .env; about $0.3-0.6 for both tests on Sonnet 5.5). A normal
`pytest` run skips them, even when a key is present.
"""

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from src.agents import a3_actions as a3
from src.contracts import CaseState, Source, TurnInput

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
pytestmark = pytest.mark.skipif(
    os.getenv("ACME_LIVE_TESTS") != "1" or not os.getenv("ANTHROPIC_API_KEY"),
    reason="live API test: set ACME_LIVE_TESTS=1 and ANTHROPIC_API_KEY to run (costs money)",
)

FIXTURE = ROOT / "tests" / "fixtures" / "state_v1_S1.json"


def _show(out, warnings):
    print()
    for a in out.actions:
        print(f"  {a.action_id} {a.priority} {a.status:<18} {a.title} | {a.owner} | {a.timing}")
    for w in warnings:
        print("  warning:", w)


def test_live_first_plan_is_short_and_grounded():
    """S1 turn 1 without a previous plan: 5-7 actions, KB-02 owners, P1 within 24h."""
    s = CaseState.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
    s.actions, s.stakeholders = [], []
    out, warnings = a3.plan_actions(s, s.turn_input)
    _show(out, warnings)
    assert 3 <= len(out.actions) <= 8
    assert all(a3._is_staff(a.owner) for a in out.actions)
    assert all(a.basis_source_ids for a in out.actions)
    assert any(a.priority == "P1" for a in out.actions)


def test_live_turn_2_updates_instead_of_duplicating():
    """S1 turn 2: the lab result completes the sample action (citing U-02), no duplicates."""
    s = CaseState.model_validate_json(FIXTURE.read_text(encoding="utf-8"))
    s.version = 2
    text = ((ROOT / "tests" / "scenarios" / "S1" / "turn_2.md").read_text(encoding="utf-8")
            .split("## User message")[1].split("##")[0].replace(">", "").replace("**", "").strip())
    s.sources.append(Source(source_id="U-02", title="User message: Quality lab result on 2 PCX-2609-B units",
                            origin="user_text", category="incident_evidence", time_relevance="current",
                            added_in_version=2))
    turn = TurnInput(intent="NEW_INFO", user_text=text)
    s.turn_input = turn
    out, warnings = a3.plan_actions(s, turn)
    _show(out, warnings)
    sample = next((a for a in out.actions if a.action_id == "ACT-001"), None)
    assert sample is not None and sample.status == "completed" and "U-02" in sample.result_evidence_source_ids
    titles = [a.title.lower() for a in out.actions if s.action(a.action_id) is None]
    assert not any("retrieve" in t and "test" in t for t in titles)  # no copy of ACT-001
