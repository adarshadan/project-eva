"""The performance score (design review "Eva: think before acting"): points per verified outcome, computed by
code from verification, never reported by the model. Starting values in config.STEP_POINTS, to be tuned
from logs/scores.jsonl after about 20 runs (approved 16 Dec)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from typing import Optional

log = logging.getLogger(__name__)

DEFAULT_POINTS = {"match": 3, "subgoal": 10, "observed": -1, "refused": -1, "missed": -5, "surprise": -8,
                  "harmful": -20, "false_done": -30, "asked": 0}
DEFAULT_DROP = 15                       # this many points lost without progress: ask the person


def _points() -> dict:
    try:
        import config
        return {**DEFAULT_POINTS, **(getattr(config, "STEP_POINTS", None) or {})}
    except Exception:
        return dict(DEFAULT_POINTS)


def scores_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".eva", "logs", "scores.jsonl")


class Score:
    def __init__(self, job: str = "", path: Optional[str] = None, drop: Optional[int] = None):
        self.job, self.path = job, path if path is not None else scores_path()
        self.points = _points()
        try:
            import config
            self.drop = int(drop if drop is not None else getattr(config, "STEP_SCORE_DROP", DEFAULT_DROP))
        except Exception:
            self.drop = DEFAULT_DROP
        self.total, self.best_since_progress = 0, 0
        self.counts: dict[str, int] = {}
        self.last: list[str] = []
        self.unknown_run = 0                    # exploratory steps in a row (at most 3, approved 16 Dec)

    def add(self, record) -> int:
        """Scores a closed or refused record; writes one JSON line (no typed text, no values)."""
        pts = int(self.points.get(record.outcome, 0))
        record.points = pts
        self.total += pts
        self.counts[record.outcome] = self.counts.get(record.outcome, 0) + 1
        self.last = (self.last + [record.outcome])[-3:]
        if record.outcome == "match":
            self.best_since_progress = self.total
        if record.author != "code":             # Eva's own refocus is not an exploratory guess
            # blind exploration: a step that predicted nothing AND changed nothing. One that visibly changed the
            # screen moved the job, even without a prediction, and resets the count
            blind = record.outcome == "observed" and not (record.result or {}).get("screen_changed")
            self.unknown_run = self.unknown_run + 1 if blind else 0
        if self.path:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"t": round(time.time(), 1), "job": hashlib.sha256(self.job.encode("utf-8")).hexdigest()[:12], "step": record.seq,
                                        "action": record.action.get("action"), "outcome": record.outcome,
                                        "points": pts, "total": self.total, "author": record.author}) + "\n")
            except OSError:
                log.debug("score: could not write %s", self.path)
        return pts

    def dropped(self) -> bool:
        """Lost `drop` points since the last verified step: ask the person."""
        return self.best_since_progress - self.total >= self.drop

    def line(self) -> str:
        return (f"Score so far: {self.total} (last: {', '.join(self.last) or 'none'}). Points: as predicted "
                f"{self.points['match']:+d}, missed {self.points['missed']:+d}, surprise {self.points['surprise']:+d}, "
                f"content you did not write {self.points['harmful']:+d}, refused {self.points['refused']:+d}.")
