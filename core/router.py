"""Eva core -- which brain answers the next step of a screen job, and from which view of the screen.

2026-12-15 (Skydive comparison, code review): every operator step sent a screenshot to the large vision
model and got ONE action back, 4 to 8 s a step under a 30-a-minute limit. Most steps do not need eyes or
the big model: the window's accessibility tree already names every control, and "click Save, type the
name, press Enter" is easy. This module only DECIDES; it calls nothing.

    mode   "text"   the screen as text (UI Automation tree), several actions per model call
           "vision" the screenshot with numbered boxes, one action per call (the old loop) -- for windows
                    that publish no structure (games, canvases, video), a zoom, a word game, or when the
                    text view has failed to move the job on
    tier   "fast"   the small quick model (config.OPERATOR_FAST_MODEL) for a simple next step
           "strong" the main model chain for planning a long job, recovering from a step that did not
                    work, or following something the person just said

Pure functions over plain data, so the checks drive it without Windows or a model.
"""
import re
from dataclasses import dataclass

# words in a goal that mean several dependent parts, comparison or judgement: the strong model plans those
_HARD_WORDS = re.compile(
    r"\b(then|after that|afterwards|compare|cheapest|best|each|every|all of|until|unless|if it|whichever|"
    r"summari[sz]e|decide|choose|figure out|work out|which one|and also|as well as|both)\b", re.I)
# "not confirmed" is not trouble: the window DID change, and the next round reads what it changed to
# (desktop scenario 2026-12-15: Ctrl+S opened "Save as", the expect said "Save As dialog", and every such
# step went to the strong model as a failure).
_TROUBLE = ("did NOT change", "FAILED", "WARNING", "does not fit", "no longer on screen", "could not",
            "declined", "not repeating", "moved nothing")


@dataclass(frozen=True)
class Route:
    mode: str      # "text" | "vision"
    tier: str      # "fast" | "strong"
    why: str


def interactive_count(obs) -> int:
    """Controls in a text observation that a person could act on (images do not count)."""
    return len([m for m in (obs or {}).get("marks") or [] if m.get("role") != "image"])


def readable(obs, min_marks=6) -> bool:
    """Enough structure to work from text. Many controls is enough. A short form (four fields and a
    button) is enough too when its controls have names and the window has words around them; a canvas or
    a game publishes no named controls and little text, and goes to the eyes (scenario suite, 2026-12-15:
    a five-control flight search went to vision under a plain "fewer than 6 controls" rule)."""
    n = interactive_count(obs)
    if n >= min_marks:
        return True
    named = len([m for m in (obs or {}).get("marks") or [] if m.get("role") != "image" and str(m.get("name") or "").strip()])
    return named >= 2 and named + len((obs or {}).get("texts") or []) >= min_marks


def goal_is_hard(goal: str) -> bool:
    g = " ".join(str(goal or "").split())
    return len(g.split()) > 22 or bool(_HARD_WORDS.search(g)) or g.count(",") >= 3


def last_step_troubled(history) -> bool:
    last = history[-1] if history else ""
    return any(k in last for k in _TROUBLE)


def choose(goal, text_obs, history, *, notes_changed=False, game=False, zoom_pending=False, text_misses=0,
           min_marks=6, max_text_misses=3, first_round=False, router_on=True, recovering=0,
           vision_down=False) -> Route:
    """The route for the next model call.

    text_obs       the text view of the screen now (None when it could not be read)
    history        the steps so far, each with what it changed (the operator's own lines)
    notes_changed  the person said something since the last call
    game           a game whose rules card is in use (game_play.py) -- from the picture only when its
                   window cannot be read as text
    zoom_pending   the model asked to look closer at an area
    text_misses    text rounds in a row that did not move the job on
    first_round    no action taken yet in this job
    router_on      False = always the strong model (one model does all, as before)
    text_misses    rounds in a row that did not move the job on: one short of max_text_misses, the strong model
                   rethinks with what was tried; at max_text_misses the person is asked (mode "ask")
    recovering     failed rounds in a row (core/recovery.py): the FIRST recovery stays on the fast model
                   with the diagnosis in its prompt; only a second failure goes to the strong one. The
                   screenshot is the last resort: max_text_misses rounds (fast, then strong recovery) that
                   did not move the job on, or a tree that is empty or unusable.
    vision_down    the vision model just failed twice: a readable window goes by text for a few steps
    """
    if vision_down and text_obs is not None and readable(text_obs, min_marks):
        return Route("text", "strong", "the vision model is not answering: working from the control list")
    if zoom_pending:
        return Route("vision", "strong", "a closer look was asked for")
    if game and not (text_obs is not None and readable(text_obs, min_marks)):
        # a game is read from text when its window can be (its controls, or words read locally by OCR);
        # the picture model only when it cannot (2026-12-15: less dependence on the vision model)
        return Route("vision", "strong", "a game board is read from the picture")
    if text_obs is None:
        return Route("vision", "strong", "the window's structure could not be read")
    if not readable(text_obs, min_marks):
        return Route("vision", "strong", "the window publishes too few controls to work from text")
    if text_misses >= max_text_misses:
        # the window CAN be read, and a fresh think did not help either: the person, not a picture model
        # (2026-12-15: with the vision model not answering, a stuck job went round the same steps)
        return Route("ask", "strong", f"stuck: {text_misses} rounds did not move the job on, even after rethinking")
    if text_misses >= max_text_misses - 1:
        return Route("text", "strong", f"stuck: {text_misses} rounds did not move the job on -- rethinking")
    if not router_on:
        return Route("text", "strong", "router off")
    if notes_changed:
        return Route("text", "strong", "the person just said something")
    if last_step_troubled(history):
        if recovering <= 1:
            return Route("text", "fast", "recovering: a different approach from the diagnosis")
        return Route("text", "strong", f"recovery did not work {recovering} times")
    if first_round and goal_is_hard(goal):
        return Route("text", "strong", "planning a job with several parts")
    return Route("text", "fast", "a simple next step")
