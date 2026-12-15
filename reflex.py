"""Eva -- real-time play: decisions many times a second, no model in the loop.

The language model is far too slow to react in real time (2-5 s a step); a
controller here watches an area at 30-60 frames a second and presses the key
itself. The model only starts it and hears how it went. It knows no game or
app: what to react to is given when it starts.

  ReactActivity    when something in an area changes, a colour appears, or
                   words appear -> press a key / click. Covers reaction
                   tests, "press space when it turns green", rhythm prompts,
                   "click whenever the button appears".

Every controller ends when stopped, at its time limit, or after its number of
reactions, and reports how it went.
"""
import time

import activities
import perception
from logger import get_logger

log = get_logger(__name__)


def _np():
    import numpy as np
    return np


def _cv():
    import cv2
    return cv2


class _FrameLoop(activities.Activity):
    fps = 45

    def __init__(self, title, region, window=None, max_seconds=600, grabber=None, hands=None, key="space"):
        super().__init__(title, max_seconds, window=window, region=region)
        self._grabber = grabber
        self._hands = hands
        self.key = key
        self.score = 0

    def hands(self):
        return self._hands or perception.hands()

    def press(self, keys=None, hold=0.03):
        k = keys or self.key
        if k == "click":
            l, t, r, b = self.region
            self.hands().click((l + r) // 2, (t + b) // 2)
        else:
            self.hands().tap(k, hold)

    def _finish(self, ctx, how_far):
        """How the game ended, in words: crashed, time limit, or stopped."""
        if self.outcome == "stopped" and self.result:       # e.g. the person switched windows
            return
        if ctx.stop_event.is_set():
            self.result = f"stopped -- {how_far}"
        elif self.outcome == "timeout":
            self.result = f"time's up and still going -- {how_far}"
        else:
            self.outcome = self.outcome or "done"
            self.result = f"game over -- {how_far}"

    def frames(self, ctx):
        """Frames of the playing field only (borders and margins trimmed,
        re-measured every 2 s), at self.fps."""
        g = self._grabber or perception.Grabber(self.region)
        period = 1.0 / self.fps
        box, measured = None, 0.0
        try:
            while ctx.alive():
                t0 = time.monotonic()
                frame = g.grab()
                if box is None or t0 - measured > 2.0:
                    box, measured = perception.playfield(frame), t0
                x0, y0, x1, y1 = box
                yield t0, frame[y0:y1, x0:x1]
                left = period - (time.monotonic() - t0)
                if left > 0:
                    time.sleep(left)
        finally:
            if self._grabber is None:
                g.close()


# ---------------------------------------------------------------------------------------
# Flappy Bird and clones
# ---------------------------------------------------------------------------------------
class ReactActivity(_FrameLoop):
    """When `trigger` happens in the area, do `action`. trigger: change (the
    picture changes by more than `threshold`), colour (`colour` [r,g,b] covers
    more than `threshold` of the area), text (words appear, read locally).
    action: a key ("space"), "click" (the middle of the area) or {"x","y"}."""
    kind = "react"
    fps = 60

    def __init__(self, region, trigger="change", action="space", colour=None, text=None, threshold=None,
                 cooldown=0.3, times=0, window=None, max_seconds=600, **kw):
        super().__init__("Watching and reacting", region, window, max_seconds, key=action, **kw)
        self.trigger = trigger
        self.colour = colour
        self.text = (text or "").lower()
        self.threshold = threshold if threshold is not None else {"change": 0.03, "colour": 0.3}.get(trigger, 0)
        self.cooldown = cooldown
        self.times = int(times or 0)

    def fired(self, frame, baseline):
        np = _np()
        if self.trigger == "change":
            return perception.changed(baseline, frame) > self.threshold
        if self.trigger == "colour" and self.colour:
            b, g, r = int(self.colour[2]), int(self.colour[1]), int(self.colour[0])
            hit = (np.abs(frame.astype(np.int16) - np.array([b, g, r], np.int16)).max(axis=2) < 40)
            return hit.mean() > self.threshold
        if self.trigger == "text" and self.text:
            return self.text in perception.read_text(frame).lower()
        return False

    def run(self, ctx):
        baseline, last, n, last_ocr = None, 0.0, 0, 0.0
        for now, frame in self.frames(ctx):
            if baseline is None:
                baseline = frame
                continue
            if self.trigger == "text" and now - last_ocr < 0.3:
                continue
            last_ocr = now
            if now - last >= self.cooldown and self.fired(frame, baseline):
                act = self.key
                if isinstance(act, dict):
                    self.hands().click(act["x"], act["y"])
                else:
                    self.press(act)
                n, last = n + 1, now
                self.score = n
                ctx.progress(f"reacted {n} times")
                if self.times and n >= self.times:
                    self.outcome, self.result = "done", f"reacted {n} times"
                    return
                time.sleep(self.cooldown)
                baseline = None                        # the new picture is the new normal
        self.result = self.result or f"reacted {n} times"
