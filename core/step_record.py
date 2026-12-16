"""The step record: the four pillars every action must carry (design review "Eva: think before acting", 2026-12-16).

1. done     -- what was done: the closed records before this one, written by CODE from verified results
2. now      -- what is happening: a fresh reading of the screen and state (core/belief.py), written by CODE
3. plan     -- what will be done: the action, why, and the exact expected change, written by the MODEL
4. impact   -- what it could do to earlier progress, and harm: stated by the model, RECOMPUTED by code (code wins)

A record moves only through fixed states; any other transition raises, so no pillar can be skipped:

    drafted -> validated -> executed -> verified -> closed
    drafted | validated -> refused -> closed
"""
from __future__ import annotations

import dataclasses
import time
from typing import Any, Optional

DRAFTED, VALIDATED, EXECUTED, VERIFIED, CLOSED, REFUSED = (
    "drafted", "validated", "executed", "verified", "closed", "refused")

_ALLOWED: dict[str, frozenset[str]] = {
    DRAFTED: frozenset({VALIDATED, REFUSED}),
    VALIDATED: frozenset({EXECUTED, REFUSED}),
    EXECUTED: frozenset({VERIFIED}),
    VERIFIED: frozenset({CLOSED}),
    REFUSED: frozenset({CLOSED}),
    CLOSED: frozenset(),
}

# What an action may do beyond its expected change (pillar 4). A fixed list: code reasons over it.
RISKS = ("none", "creates", "overwrites", "deletes", "pastes", "closes", "sends", "pays", "runs")


class StepError(RuntimeError):
    """A record was moved in a way the design does not allow."""


@dataclasses.dataclass
class StepRecord:
    seq: int                                   # this job's step number
    author: str                                # "model" (planned) or "code" (a restore, a refocus)
    done: tuple[str, ...]                      # pillar 1, code-written
    now: Any                                   # pillar 2, a belief.Reading
    action: dict                               # pillar 3: the action itself
    why: str                                   # pillar 3: how it moves the goal forward
    expect: list[dict]                         # pillar 3: the exact expected change (core/verify.py vocabulary)
    risk: list[str]                            # pillar 4 as the model stated it
    code_risk: list[str] = dataclasses.field(default_factory=list)   # pillar 4 as code computed it
    state: str = DRAFTED
    outcome: str = ""                          # match | missed | surprise | harmful | observed | refused
    because: str = ""                          # why: the refusal reason, or what verification found
    points: int = 0
    result: Optional[dict] = None              # what the tool reported
    said: str = ""                             # the action in words, for the history
    opened_at: float = dataclasses.field(default_factory=time.monotonic)

    def move(self, to: str) -> None:
        if to not in _ALLOWED.get(self.state, frozenset()):
            raise StepError(f"step {self.seq}: {self.state} -> {to} is not allowed")
        self.state = to

    @property
    def is_open(self) -> bool:
        return self.state != CLOSED

    def missing(self) -> list[str]:
        """The pillars that are empty. Pillar 1 is never empty: the first step's says so."""
        gaps = []
        if not self.done:
            gaps.append("what was done")
        if self.now is None:
            gaps.append("what is happening")
        if not self.action or not self.action.get("action"):
            gaps.append("the action")
        if not str(self.why or "").strip():
            gaps.append("why")
        if not self.expect:
            gaps.append("the expected change")
        if not self.risk:
            gaps.append("the impact")
        return gaps

    def summary(self) -> str:
        """One line for the next record's pillar 1."""
        tail = f" ({self.because})" if self.because else ""
        return f"{self.seq}. {self.said or self.action.get('action')} -> {self.outcome or self.state}{tail}"[:220]
