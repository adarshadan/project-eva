"""Eva core -- the swappable brain behind the screen operator.

The operator asks for text in, text out, at a tier ("fast" or "strong"). Which model answers is set here
and in config.py, never in the operator, so the brain can be changed (another free model today, Claude
later) without touching the loop:

    config.OPERATOR_FAST_MODEL     "provider:model" for simple steps; "" = no fast route (strong does all)
    config.OPERATOR_STRONG_MODEL   "provider:model" for planning and recovery; "" = the main chain
                                   (MODEL_ID, then MODEL_FALLBACKS), as every other call uses

A brain of a different kind (another SDK, a local server) is a class with the same .text() method,
installed with set_brain(). The fast model failing or answering nothing is never the end of a step: the
strong one answers instead.
"""
from logger import get_logger

log = get_logger(__name__)

SYSTEM = ("You operate a Windows PC for the person, reading the screen as a list of its controls. "
          "Reply with ONE JSON object and nothing else.")


FINISH = ("\n\nYOU HAVE ALREADY THOUGHT ABOUT THIS and ran out of time. Your thinking so far:\n<<<\n{thought}\n>>>\n"
          "Do not start over. Keep what you worked out, settle what is open with the most likely choice, and give the "
          "answer NOW in the form asked for.")
HARD = ("\n\nThis step has to be worked out. First list for yourself every fact and rule that limits the choice, exactly as "
        "the screen shows them. Then take a candidate and test it against each of them in turn; at the first one it breaks, "
        "drop it and take another. Answer with one that breaks none.")


class ModelBrain:
    """Models through core/llm.py: shared rate pacing, provider presets and keys, retries."""

    def __init__(self, fast_ref=None, strong_ref=None, effort=None):
        import config
        self.fast_ref = getattr(config, "OPERATOR_FAST_MODEL", "") if fast_ref is None else fast_ref
        self.strong_ref = getattr(config, "OPERATOR_STRONG_MODEL", "") if strong_ref is None else strong_ref
        self.effort = effort or {"fast": "low", "strong": str(getattr(config, "OPERATOR_PLANNER_EFFORT", "low"))}
        self.last = {"tier": None, "ref": None}

    def _finished(self, out, prompt, system, ask):
        """An answer cut off for thinking too long is finished from its own thinking, not begun again. 2026-12-22
        14:58-15:00: a guess was thought about three times, 135 s, and each time everything worked out was lost."""
        from core import llm
        thought = str(out.get("thought") or "").strip()
        if str(out.get("content") or "").strip() or not out.get("runaway") or len(thought) < 200:
            return out
        log.info("Thinking was cut off -- answering from what was worked out so far")
        msgs = [{"role": "user", "content": prompt + FINISH.format(thought=thought[-7000:])}]
        # Thinking switched off, and not the model that was just too slow: 2026-12-22 16:07-16:09 the finishing answer thought
        # again, was cut off again, and four minutes brought one step.
        try:
            with llm.thinking("off", 15):
                done = llm.call(msgs, system, None)
            if str(done.get("content") or "").strip():
                return done
        except Exception as e:
            log.info(f"The quick finish did not work ({type(e).__name__}: {str(e)[:100]})")
        with llm.thinking("low", 15):
            return ask(msgs)

    def text(self, prompt, tier="strong", system=SYSTEM):
        """tier "hard": a step that has to be worked out -- the main chain, thinking longer."""
        from core import llm
        if tier == "hard":
            prompt += HARD
            ask = lambda m: llm.call(m, system, None)
            with llm.thinking("medium", 60):
                out = ask([{"role": "user", "content": prompt}])
            out = self._finished(out, prompt, system, ask)
            self.last = {"tier": "hard", "ref": "chain"}
            return str(out.get("content") or "")
        msgs = [{"role": "user", "content": prompt}]
        if tier == "fast" and self.fast_ref:
            try:
                with llm.thinking(self.effort.get("fast", "low"), 9):
                    out = llm.ask_one(msgs, system, self.fast_ref)
                out = self._finished(out, prompt, system, lambda m: llm.ask_one(m, system, self.fast_ref))
                content = str(out.get("content") or "").strip()
                if content and not out.get("provider_error"):
                    self.last = {"tier": "fast", "ref": self.fast_ref}
                    return content
                log.info(f"Fast model {self.fast_ref} answered nothing usable -- asking the strong one")
            except Exception as e:
                log.info(f"Fast model {self.fast_ref} failed ({type(e).__name__}: {str(e)[:100]}) -- "
                         "asking the strong one")
        with llm.thinking(self.effort.get("strong", "low"), 22):
            if self.strong_ref:
                try:
                    out = llm.ask_one(msgs, system, self.strong_ref)
                    out = self._finished(out, prompt, system, lambda m: llm.ask_one(m, system, self.strong_ref))
                    content = str(out.get("content") or "").strip()
                    if content:
                        self.last = {"tier": "strong", "ref": self.strong_ref}
                        return content
                except Exception as e:
                    log.info(f"Strong model {self.strong_ref} failed ({str(e)[:100]}) -- using the main chain")
            out = llm.call(msgs, system, None)
            out = self._finished(out, prompt, system, lambda m: llm.call(m, system, None))
        self.last = {"tier": "strong", "ref": "chain"}
        return str(out.get("content") or "")


_BRAIN = {"b": None}


def get_brain():
    if _BRAIN["b"] is None:
        _BRAIN["b"] = ModelBrain()
    return _BRAIN["b"]


def set_brain(brain):
    """Install another brain (anything with .text(prompt, tier, system) -> str); None = back to the default."""
    _BRAIN["b"] = brain
