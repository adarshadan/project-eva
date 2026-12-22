"""Eva core -- who has the floor: hearing the person begin to talk over her, while she is still talking.

Before 2026-12-22 she found out only when the phrase was over: the person finished, 1.3 s of silence passed,
the phrase was recognised, and only then did she stop. For the whole of what they said she talked over them.

FloorWatch is fed one microphone chunk at a time while she speaks and answers one question: is there sound here
that her own voice does not account for? She knows what she is playing (core/hearing_turns.EvaOutput) and learns
how loudly it comes back into this microphone (the coupling: almost nothing with earbuds, a lot with laptop
speakers). Sound clearly above that, lasting OVER_SECONDS, is somebody else.

It only makes her PAUSE. What was said decides the rest (core/speaker.Speaker): words for her, and she drops
the line and answers; a cough, "mm-hm" or somebody else's voice, and she picks up where she was.
Pure: no devices, no Qt.
"""
import collections
import re

OVER_SECONDS = 0.25          # this much of ...
WINDOW_SECONDS = 0.45        # ... the last this-long must be more than her own voice coming back
LEARN_SECONDS = 0.4          # her own voice must have been heard back this long before anything is judged
MARGIN = 2.5                 # how far above her expected echo counts as somebody else
VOICE_SHARE = 0.25           # and at least this share of the person's usual loudness, when it is known


class FloorWatch:
    def __init__(self, chunk_seconds):
        self.sec = float(chunk_seconds)
        self.ratios = collections.deque(maxlen=max(8, int(4.0 / self.sec)))    # mic / her output, her voice alone
        self.recent = collections.deque(maxlen=max(2, int(round(WINDOW_SECONDS / self.sec))))
        self.need = max(2, int(round(OVER_SECONDS / self.sec)))
        self.learn_n = max(3, int(round(LEARN_SECONDS / self.sec)))

    def coupling(self):
        """How loudly her voice comes back, as a share of what she plays; None until it has been heard."""
        if len(self.ratios) < self.learn_n:
            return None
        v = sorted(self.ratios)
        return v[min(len(v) - 1, int(len(v) * 0.9))]

    def feed(self, level, her_level, gate, voice_level=None):
        """level: this chunk's loudness; her_level: the loudest she was in the time her voice takes to come
        back. True once somebody is talking over her."""
        if her_level <= 1.0:                     # she is between words, or her sound is unknown: no judgement
            return False
        ratio = level / her_level
        c = self.coupling()
        if c is None:
            self.ratios.append(ratio)
            return False
        over = level > max(gate, c * her_level * MARGIN, (voice_level or 0.0) * VOICE_SHARE)
        self.recent.append(over)
        if not over:
            self.ratios.append(ratio)
        if sum(self.recent) >= self.need:
            self.recent.clear()
            return True
        return False

    def quiet(self):
        """She stopped or began a new line: half-gathered evidence does not carry over."""
        self.recent.clear()

    def false_alarm(self):
        """She stopped and it was nothing for her: a cough, or her own voice after the volume was turned up. She
        measures her echo afresh over the next LEARN_SECONDS of her own speech: a louder echo is still there then,
        a cough is not. Deciding from the sound itself which of the two it was proved unreliable (a cough can follow
        the rhythm of what she was saying), and taking a cough for echo left her deaf to the next interruption."""
        self.quiet()
        self.ratios.clear()


# "mm-hm", "right", "go on": listening, not interrupting. Every word must be one of these.
_LISTENING = re.compile(
    r"^(?:(?:m+h*m*|h+m+|uh huh|yeah|yep|yes|okay|ok|right|sure|i see|got it|go on|continue|nice|cool|great|"
    r"interesting|oh|ah|wow|really|alright)[\s,.!]*)+$", re.I)


def only_listening(text) -> bool:
    t = re.sub(r"-", " ", str(text or "")).strip()
    return len(t.split()) <= 4 and "?" not in t and bool(_LISTENING.match(t))
