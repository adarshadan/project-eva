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


class ModelBrain:
    """Models through core/llm.py: shared rate pacing, provider presets and keys, retries."""

    def __init__(self, fast_ref=None, strong_ref=None, effort=None):
        import config
        self.fast_ref = getattr(config, "OPERATOR_FAST_MODEL", "") if fast_ref is None else fast_ref
        self.strong_ref = getattr(config, "OPERATOR_STRONG_MODEL", "") if strong_ref is None else strong_ref
        self.effort = effort or {"fast": "low", "strong": str(getattr(config, "OPERATOR_PLANNER_EFFORT", "low"))}
        self.last = {"tier": None, "ref": None}

    def text(self, prompt, tier="strong", system=SYSTEM):
        from core import llm
        msgs = [{"role": "user", "content": prompt}]
        if tier == "fast" and self.fast_ref:
            try:
                with llm.thinking(self.effort.get("fast", "low"), 30):
                    out = llm._call_model(msgs, system, None, ref=self.fast_ref)
                content = str(out.get("content") or "").strip()
                if content and not out.get("provider_error"):
                    self.last = {"tier": "fast", "ref": self.fast_ref}
                    return content
                log.info(f"Fast model {self.fast_ref} answered nothing usable -- asking the strong one")
            except Exception as e:
                log.info(f"Fast model {self.fast_ref} failed ({type(e).__name__}: {str(e)[:100]}) -- "
                         "asking the strong one")
        with llm.thinking(self.effort.get("strong", "low"), 60):
            if self.strong_ref:
                try:
                    out = llm._call_model(msgs, system, None, ref=self.strong_ref)
                    content = str(out.get("content") or "").strip()
                    if content:
                        self.last = {"tier": "strong", "ref": self.strong_ref}
                        return content
                except Exception as e:
                    log.info(f"Strong model {self.strong_ref} failed ({str(e)[:100]}) -- using the main chain")
            out = llm.call(msgs, system, None)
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
