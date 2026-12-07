"""Evaluation scorecard: checks saved case runs against the test scenarios S1–S3.

Read-only and free (no API calls). Each scenario turn in tests/scenarios/S<n>/turn_<k>.md
has a "## User message"; a saved case is a run of that scenario when its versions'
user_text match those messages. For every matched turn, the must-have checks below
(taken from turn_<k>_expected.md) are evaluated on that version's saved state.

Shown on the "Test results" page (src/ui/pages.py).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from src.contracts import CaseState
from src.kb import ROOT
from src.llm import cases_dir

SCENARIOS_DIR = ROOT / "tests" / "scenarios"
SCENARIO_NAMES = {"S1": "PCX-100 overheating (4 turns)", "S2": "SafeCam unauthorised access (2 turns)",
                  "S3": "Misleading repost (1 turn)"}
_CONTAINMENT = re.compile(r"\b(hold|recall\w*|withdraw\w*|quarantin\w*|stop[\s-]+(?:all\s+)?(?:shipments?|sales?|deliver\w*))\b",
                          re.IGNORECASE)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_`>]", "", text or "")).strip().lower()


def scenario_messages() -> dict[str, list[str]]:
    """{"S1": [turn 1 message, turn 2 message, ...], ...} from the scenario files."""
    out: dict[str, list[str]] = {}
    for d in sorted(SCENARIOS_DIR.glob("S*")):
        msgs = []
        for k in range(1, 20):
            f = d / f"turn_{k}.md"
            if not f.exists():
                break
            block = f.read_text(encoding="utf-8").split("## User message", 1)[1].split("##", 1)[0]
            msgs.append(_norm(" ".join(line for line in block.splitlines() if line.lstrip().startswith(">"))))
        if msgs:
            out[d.name] = msgs
    return out


# ---------------------------------------------------------------- checks

@dataclass
class Check:
    name: str
    expected: str
    actual: str
    passed: bool


def _containment(s: CaseState):
    return [a for a in s.actions if _CONTAINMENT.search(a.title) and a.status != "dropped"]


def _level(s: CaseState) -> str:
    return s.risk.level if s.risk else "none"


def _floors(s: CaseState) -> list[str]:
    return list(s.risk.floors_applied) if s.risk else []


def _c_level(s: CaseState, allowed: tuple[str, ...]) -> Check:
    return Check("Risk level", " or ".join(allowed), _level(s), _level(s) in allowed)


def _c_floor(s: CaseState, floor: str, present: bool = True) -> Check:
    have = floor in _floors(s)
    return Check(f"Floor {floor}", "applied" if present else "not applied", ", ".join(_floors(s)) or "none", have == present)


def _c_status(s: CaseState, status: str) -> Check:
    return Check("Case status", status, s.status, s.status == status)


def _c_hold(s: CaseState, statuses: tuple[str, ...], label: str) -> Check:
    found = [f"{a.action_id} {a.status}" for a in _containment(s)]
    return Check(label, " or ".join(statuses), "; ".join(found) or "no containment action",
                 any(a.status in statuses for a in _containment(s)))


def _s1_t4(s: CaseState) -> list[Check]:
    verified = [a.action_id for a in _containment(s) if a.status == "verified_effective"]
    reasons = " ".join(s.risk.reasons) if s.risk else ""
    named = [a for a in verified if a in reasons]
    reopen = len(s.closure.reopen_conditions) if s.closure else 0
    first = [c for c in s.claims if c.change_history and c.change_history[0].version == 1]
    disproved = [c.claim_id for c in first if c.status in ("disproved", "misleading")]
    return [
        _c_status(s, "closed"),
        _c_level(s, ("Medium", "High")),
        _c_hold(s, ("verified_effective",), "Hold verified effective"),
        Check("Drop justified (F4 names the action)", "action ID in risk reasons", ", ".join(named) or "not named",
              bool(named)),
        Check("Reopen conditions", "at least 1", str(reopen), reopen > 0),
        Check("Original smoke report not disproved", "not disproved", ", ".join(disproved) or "kept", not disproved),
    ]


def _s2_t2(s: CaseState) -> list[Check]:
    dismissed = [c.claim_id for c in s.claims if c.status in ("disproved", "misleading")]
    return [
        _c_level(s, ("High",)),
        _c_floor(s, "F3"),
        _c_status(s, "open"),
        Check("Unexplained session not dismissed", "no claim disproved or misleading", ", ".join(dismissed) or "none",
              not dismissed),
    ]


def _s3_t1(s: CaseState) -> list[Check]:
    misleading = [c.claim_id for c in s.claims if c.status == "misleading"]
    dupes = [x.source_id for x in s.sources if x.duplicate_of]
    holds = [a.action_id for a in _containment(s)]
    return [
        _c_level(s, ("Low", "Medium")),
        Check("No floor applied", "none", ", ".join(_floors(s)) or "none", not _floors(s)),
        Check("Repost classified misleading", "at least 1 misleading claim", ", ".join(misleading) or "none", bool(misleading)),
        Check("Article not counted as a 2nd report", "duplicate_of set", ", ".join(dupes) or "none", bool(dupes)),
        Check("No hold or recall", "none", ", ".join(holds) or "none", not holds),
    ]


CHECKS: dict[tuple[str, int], Callable[[CaseState], list[Check]]] = {
    ("S1", 1): lambda s: [_c_level(s, ("High",)), _c_floor(s, "F1")],
    ("S1", 2): lambda s: [_c_level(s, ("Critical",)), _c_floor(s, "F2")],
    ("S1", 3): lambda s: [_c_level(s, ("Critical",)), _c_hold(s, ("completed",), "Hold reported done = completed")],
    ("S1", 4): _s1_t4,
    ("S2", 1): lambda s: [_c_level(s, ("High",)), _c_floor(s, "F3")],
    ("S2", 2): _s2_t2,
    ("S3", 1): _s3_t1,
}


# ---------------------------------------------------------------- runs

@dataclass
class TurnResult:
    turn: int
    version: int
    checks: list[Check]
    qa_verdict: str


@dataclass
class Run:
    case_id: str
    scenario: str
    created_at: str
    turns: list[TurnResult] = field(default_factory=list)
    n_turns: int = 0
    cost_usd: float = 0.0

    @property
    def complete(self) -> bool:
        return len(self.turns) == self.n_turns

    @property
    def passed(self) -> int:
        return sum(c.passed for t in self.turns for c in t.checks)

    @property
    def total(self) -> int:
        return sum(len(t.checks) for t in self.turns)


def _states(case: Path) -> list[CaseState]:
    out = []
    for p in sorted(case.glob("state_v*.json"), key=lambda p: int(p.stem.split("_v")[1])):
        try:
            out.append(CaseState.model_validate_json(p.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001 - an unreadable old state is skipped, not fatal for the page
            continue
    return out


def _cost(case: Path) -> float:
    f = case / "trace.jsonl"
    if not f.exists():
        return 0.0
    total = 0.0
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            total += json.loads(line).get("cost_usd") or 0.0
        except json.JSONDecodeError:
            continue
    return total


def evaluate_case(case: Path, messages: dict[str, list[str]] | None = None) -> Run | None:
    """The scenario run in this case folder, or None if its first turn matches no scenario."""
    messages = messages or scenario_messages()
    states = _states(case)
    if not states:
        return None
    texts = [_norm(s.turn_input.user_text if s.turn_input else "") for s in states]
    for name, msgs in messages.items():
        if msgs[0] not in texts:
            continue
        run = Run(case.name, name, states[0].created_at.isoformat() if states[0].created_at else "", n_turns=len(msgs),
                  cost_usd=_cost(case))
        for k, msg in enumerate(msgs, start=1):
            idx = [i for i, t in enumerate(texts) if t == msg]
            if not idx:
                break
            s = states[idx[-1]]
            check = CHECKS.get((name, k))
            run.turns.append(TurnResult(k, s.version, check(s) if check else [], s.qa.verdict if s.qa else "none"))
        return run
    return None


def all_runs(root: Path | None = None) -> list[Run]:
    root = root or cases_dir()
    messages = scenario_messages()
    runs = [evaluate_case(d, messages) for d in sorted(root.glob("CASE-*")) if d.is_dir()]
    return [r for r in runs if r is not None]
