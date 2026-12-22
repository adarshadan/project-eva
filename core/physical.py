"""Eva core -- how an action is DONE with a body.

The page (web/avatar_3d.html, TOUCH) can put her hands on any point and make her body produce any force. This module
decides, for an action on a real thing, where she takes hold, which way the force goes, how heavy the thing is and
how it moves -- so that the window moves because she moves it, and she moves because it does.

    act = plan("move_window", args, target, screen, body)     -> Act or None (nothing physical about it)
    act.at(t) -> Moment: where her feet are, where the window is, what her body is doing at t seconds

Everything is worked out from shapes and forces: which edge faces the way it must go, whether there is room to stand
behind it (push) or only in front of it (pull), whether she can reach from the ground, whether it is above her head.
No app, no window title, no list of cases per program. Pure: no Qt, no Win32.

Units: screen pixels (Qt's), y down. A Moment's `touch` is what setTouch() takes (body heights, y up from her feet).
"""
import math
from dataclasses import dataclass, field

HAND_X = 0.36                 # her hands' distance from her centre when she faces what she is touching (body heights)
HAND_HI, HAND_LO = 0.70, 0.57  # a push: one hand a little above the other
OVERHEAD = 0.97
MAX_TRAVEL_S = 3.0            # however far it goes, nobody waits longer than this
GRIP_S, LET_GO_S = 0.36, 0.38


@dataclass
class Body:
    w: float
    h: float


@dataclass
class Moment:
    feet: tuple                    # (x, y) of her feet
    rect: tuple = None             # where the window is now (left, top, right, bottom); None = not moved by her
    touch: dict = None             # setTouch spec; None = hands free
    done: bool = False
    phase: str = ""


@dataclass
class Act:
    kind: str                      # push / pull / lift / haul / stretch / press / ... (for the log and the checks)
    start: tuple                   # where she stands before she takes hold
    total: float
    fn: object = field(repr=False)
    grounded: bool = True
    after: str = None              # what her body does when it is over (a gesture)

    def at(self, t):
        return self.fn(max(0.0, t))


# ---- weight and motion -----------------------------------------------------------------------------------------------
def heaviness(rect, screen):
    """0..1: a small dialog is light, a window as big as the screen is about as much as she can shift."""
    l, t, r, b = rect
    area = max(1, (r - l) * (b - t)) / max(1.0, float((screen[2] - screen[0]) * (screen[3] - screen[1])))
    return max(0.0, min(1.0, area ** 0.5))


def travel_time(distance, weight):
    return max(0.35, min(MAX_TRAVEL_S, 0.30 + distance / (700.0 - 360.0 * weight)))


def progress(k, weight):
    """How far a thing has gone at fraction k of its travel. Light things glide; a heavy one gives way slowly, then in
    heaves -- each push shifts it, it almost stops, she sets herself and pushes again."""
    k = max(0.0, min(1.0, k))
    e = k * k * (3 - 2 * k)
    if weight < 0.45:
        return e
    n = 3 if weight > 0.7 else 2
    wave = math.sin(2 * math.pi * n * e) / (2 * math.pi * n)
    return max(0.0, min(1.0, e - 0.75 * ((weight - 0.45) / 0.55) * wave))


def _clamp(v, lo, hi):
    return max(lo, min(hi, v)) if hi >= lo else (lo + hi) / 2


def _side_touch(face, y_hi, y_lo, **kw):
    x = HAND_X * face
    return {"l": [x, round(y_hi, 3)], "r": [x, round(y_lo, 3)], "face": face, **kw}


def _reach_from_ground(rect, ground, h):
    """Hand height (body heights above the ground) on this window's side edge that she can use standing, or None."""
    _l, top, _r, bottom = rect
    lo, hi = (ground - bottom) / h + 0.06, (ground - top) / h - 0.06
    lo, hi = max(lo, 0.45), min(hi, 0.80)
    return _clamp((HAND_HI + HAND_LO) / 2, lo, hi) if hi - lo >= 0.0 else None


# ---- the acts --------------------------------------------------------------------------------------------------------
def _carry(kind, rect_at, contact_at, touch_at, *, weight, travel, screen, body, grounded, after=None, strain=None):
    """The shape every moving act has: take hold, set herself and strain, it goes, let go.
    rect_at(p) window at progress p; contact_at(rect) -> feet; touch_at(effort, speed_px_s, p) -> touch spec."""
    strain = (0.12 + 0.42 * weight) if strain is None else strain
    t1, t2, t3 = GRIP_S, GRIP_S + strain, GRIP_S + strain + travel
    total = t3 + LET_GO_S
    effort = 0.30 + 0.65 * weight

    def fn(t):
        if t < t1:
            r = rect_at(0.0)
            return Moment(contact_at(r), r, touch_at(0.10 + 0.25 * effort * t / t1, 0.0, 0.0), phase="grip")
        if t < t2:
            r, k = rect_at(0.0), (t - t1) / max(1e-6, strain)
            return Moment(contact_at(r), r, touch_at(effort * (0.4 + 0.75 * k), 0.0, 0.0), phase="strain")
        if t < t3:
            k = (t - t2) / travel
            p = progress(k, weight)
            r = rect_at(p)
            a, b = contact_at(rect_at(progress(k - 0.02, weight))), contact_at(rect_at(progress(k + 0.02, weight)))
            v = (b[0] - a[0]) / (0.04 * travel)
            return Moment(contact_at(r), r, touch_at(effort, v, p), phase="move")
        r = rect_at(1.0)
        k = min(1.0, (t - t3) / LET_GO_S)
        return Moment(contact_at(r), r, touch_at(0.12, 0.0, 1.0) if k < 0.45 else None, done=t >= total, phase="let go")
    return Act(kind, contact_at(rect_at(0.0)), total, fn, grounded, after)


def move(rect, dest, screen, body):
    """The window goes from where it is to `dest` (left, top). Sideways she pushes from behind if there is room to
    stand there, else pulls from in front; upward she lifts it from below; downward she hangs on it."""
    l, t, r, b = rect
    dx, dy = dest[0] - l, dest[1] - t
    dist = math.hypot(dx, dy)
    if dist < 24:
        return None
    sl, _st, sr, ground = screen
    weight, h, w = heaviness(rect, screen), body.h, body.w
    travel = travel_time(dist, weight)

    def rect_at(p):
        x, y = round(l + dx * p), round(t + dy * p)
        return (x, y, x + (r - l), y + (b - t))
    if abs(dx) >= 0.6 * abs(dy):
        way = 1 if dx > 0 else -1
        ux, uy = dx / dist, -dy / dist

        def spot(side):                             # her centre when her hands are on that edge, at the start and the end
            return [(q[0] if side < 0 else q[2]) + side * HAND_X * h for q in (rect_at(0), rect_at(1))]
        fits = lambda side: all(sl + 0.2 * w <= x <= sr - 0.2 * w for x in spot(side))       # noqa: E731
        behind, front = -way, way                   # the edge she pushes; the edge she pulls
        side = behind if fits(behind) or not fits(front) else front
        pushing = side == behind
        face = -side                                # toward the window
        y_hand = _reach_from_ground(rect_at(0), ground, h)
        if y_hand is not None and abs(dy) < 0.12 * h:
            def contact(q):
                return ((q[0] if side < 0 else q[2]) + side * HAND_X * h, ground)
            hi = y_hand + 0.065
            return _carry("push" if pushing else "pull", rect_at, contact,
                          lambda e, v, p: _side_touch(face, hi, hi - 0.13, force=[ux, uy], effort=e, speed=v,
                                                      stance="drive" if pushing else "brace",
                                                      grip="palm" if pushing else "grab"),
                          weight=weight, travel=travel, screen=screen, body=body, grounded=True,
                          after="p_wipe_brow" if weight > 0.62 else None)
        lift = _clamp((t + b) / 2 - (t + 0.10 * (b - t)), 0, 0.35 * (b - t))      # a little above the middle

        def contact_air(q):
            y = (q[1] + q[3]) / 2 - lift * 0.3
            return ((q[0] if side < 0 else q[2]) + side * HAND_X * h, _clamp(y + 0.60 * h, h, ground))
        return _carry("push" if pushing else "pull", rect_at, contact_air,
                      lambda e, v, p: _side_touch(face, 0.66, 0.54, force=[ux, uy], effort=e, speed=0,
                                                  stance="fly", grip="palm" if pushing else "grab"),
                      weight=weight, travel=travel, screen=screen, body=body, grounded=False)
    face = 0.45 if (l + r) / 2 >= (sl + sr) / 2 else -0.45
    if dy < 0 and max(b, b + dy) + OVERHEAD * h <= ground + 0.5 * h and b <= ground - 0.35 * h:
        # up: under its bottom edge, hands overhead, rising with it
        def contact_under(q):
            return (_clamp((q[0] + q[2]) / 2, q[0] + 0.3 * w, q[2] - 0.3 * w), min(ground, q[3] + OVERHEAD * h))
        return _carry("lift", rect_at, contact_under,
                      lambda e, v, p: {"l": [0.15, OVERHEAD], "r": [-0.15, OVERHEAD], "face": face, "force": [0, 1],
                                       "effort": e, "stance": "under", "grip": "palm"},
                      weight=weight, travel=travel, screen=screen, body=body, grounded=False)
    if dy > 0 and b + dy + 0.9 * h <= ground + 0.9 * h and b + 0.9 * h <= ground + 2:
        # down: she hangs from its bottom edge and her weight brings it down
        def contact_hang(q):
            return (_clamp((q[0] + q[2]) / 2, q[0] + 0.3 * w, q[2] - 0.3 * w), min(ground, q[3] + 1.0 * h))
        return _carry("haul", rect_at, contact_hang,
                      lambda e, v, p: {"l": [0.13, 1.0], "r": [-0.13, 1.0], "face": 0, "force": [0, -1],
                                       "effort": e, "stance": "hang", "grip": "grab"},
                      weight=weight, travel=travel, screen=screen, body=body, grounded=False)
    # no room above or below it: from the side, hands pressing it up or down as she goes with it
    side = -1 if l - sl >= sr - r else 1

    def contact_side(q):
        x = (q[0] if side < 0 else q[2]) + side * HAND_X * h
        y = _clamp((q[1] + q[3]) / 2, q[1] + 0.1 * h, q[3])
        return (_clamp(x, sl + 0.3 * w, sr - 0.3 * w), _clamp(y + 0.6 * h, h, ground))
    return _carry("lift" if dy < 0 else "lower", rect_at, contact_side,
                  lambda e, v, p: _side_touch(-side, 0.68, 0.52, force=[0.25 * -side, 1 if dy < 0 else -1], effort=e,
                                              speed=0, stance="fly", grip="grab"),
                  weight=weight, travel=travel, screen=screen, body=body, grounded=False)


def stretch(rect, size, screen, body):
    """The window becomes size (w, h): she takes its right edge and draws it out, or leans in and shoves it smaller."""
    l, t, r, b = rect
    nw, nh = int(size[0]), int(size[1])
    dw, dh = nw - (r - l), nh - (b - t)
    if max(abs(dw), abs(dh)) < 24:
        return None
    sl, _st, sr, ground = screen
    weight = 0.75 * heaviness((l, t, l + max(nw, r - l), t + max(nh, b - t)), screen)
    travel = travel_time(max(abs(dw), abs(dh)), weight)

    def rect_at(p):
        return (l, t, round(r + dw * p), round(b + dh * p))
    h, w = body.h, body.w
    if abs(dw) >= 0.5 * abs(dh):
        outward = dw > 0
        room = max(r, r + dw) + HAND_X * h + 0.2 * w <= sr
        face = -1 if room else 1                    # outside the edge facing in, or inside it facing out
        y_hand = _reach_from_ground(rect_at(0), ground, h)
        on_ground = y_hand is not None and _reach_from_ground(rect_at(1), ground, h) is not None

        def contact(q):
            y = ground if on_ground else _clamp((q[1] + q[3]) / 2 + 0.6 * h, h, ground)
            return (q[2] - face * HAND_X * h, y)
        hi = (y_hand or 0.60) + 0.065
        fx = 1 if outward else -1
        pushing = fx == face
        return _carry("stretch" if outward else "squeeze", rect_at, contact,
                      lambda e, v, p: _side_touch(face, hi, hi - 0.13, force=[fx, 0], effort=e,
                                                  speed=v if on_ground else 0,
                                                  stance=("drive" if pushing else "brace") if on_ground else "fly",
                                                  grip="palm" if pushing else "grab"),
                      weight=weight, travel=travel, screen=screen, body=body, grounded=on_ground)
    up = dh < 0

    def contact_v(q):
        return (_clamp((q[0] + q[2]) / 2, q[0] + 0.3 * w, q[2] - 0.3 * w), _clamp(q[3] + OVERHEAD * h, h, ground))
    reach = lambda q: _clamp((contact_v(q)[1] - q[3]) / h, 0.30, 1.02)        # noqa: E731

    def touch_v(e, v, p):
        y = round(reach(rect_at(p)), 3)
        low = y < 0.75
        return {"l": [0.15, y], "r": [-0.15, y], "face": 0.35, "force": [0, 1 if up else -1], "effort": e,
                "stance": "over" if low else ("under" if up else "hang"), "grip": "palm" if up else "grab"}
    return _carry("squeeze" if up else "stretch", rect_at, contact_v, touch_v,
                  weight=weight, travel=travel, screen=screen, body=body, grounded=False)


def _in_place(kind, feet, total, touch, *, path=None, grounded=False, after=None, hold=None):
    """An act where the thing is moved by the action itself: her body does its part before and as it happens.
    path(k) -> (feet_dx, feet_dy) in px as it goes; touch(k) -> spec, k = 0..1 over `total`."""
    def fn(t):
        k = min(1.0, t / total)
        d = path(k) if path else (0, 0)
        return Moment((feet[0] + d[0], feet[1] + d[1]), None, touch(k) if k < 0.94 else None, done=t >= total,
                      phase="act")
    a = Act(kind, feet, total, fn, grounded, after)
    a.hold = hold                                    # seconds into it when the real action must happen
    return a


def put_away(rect, screen, body):
    """Minimise: she stands on its title bar and rides it down into the taskbar."""
    l, t, r, _b = rect
    ground, h, w = screen[3], body.h, body.w
    x, y = _clamp((l + r) / 2, l + 0.4 * w, r - 0.4 * w), max(t, screen[1] + 0.55 * h)
    drop = max(0.0, ground - y)
    s = lambda k: max(0.0, min(1.0, k)) ** 2          # noqa: E731  -- it falls away under her
    return _in_place("press down", (x, y), 1.15,
                     lambda k: {"l": [0.15, 0.30], "r": [-0.15, 0.30], "face": 0.35, "force": [0, -1], "effort": 0.75,
                                "stance": "over", "grip": "palm"},
                     path=lambda k: (0, drop * s((k - 0.45) / 0.5)), hold=0.5)


def bring_up(rect, screen, body):
    """Restore: she reaches down into the taskbar and hauls it up, rising with it."""
    l, _t, r, _b = rect or ((screen[0] + screen[2]) / 2, 0, (screen[0] + screen[2]) / 2, 0)
    ground, h, w = screen[3], body.h, body.w
    x = _clamp((l + r) / 2, screen[0] + w, screen[2] - w)
    ease = lambda k: (lambda e: e * e * (3 - 2 * e))(max(0.0, min(1.0, k)))    # noqa: E731

    def touch(k):
        y = 0.18 + 0.74 * ease((k - 0.30) / 0.55)
        return {"l": [0.15, round(y, 3)], "r": [-0.15, round(y, 3)], "face": 0.35, "force": [0, 1],
                "effort": 0.75, "stance": "over" if y < 0.70 else "under", "grip": "grab"}
    return _in_place("haul up", (x, ground), 1.35, touch, grounded=True, hold=0.62)


def throw_open(rect, screen, body):
    """Maximise: in the middle of it, both arms sweep outward and it opens to fill the screen."""
    l, t, r, b = rect
    h = body.h
    x, y = (l + r) / 2, _clamp((t + b) / 2 + 0.5 * h, h, screen[3])
    ease = lambda k: (lambda e: e * e * (3 - 2 * e))(max(0.0, min(1.0, k)))    # noqa: E731

    def touch(k):
        o = ease((k - 0.30) / 0.35)
        return {"l": [0.07 + 0.29 * o, round(0.68 + 0.10 * o, 3)], "r": [-0.07 - 0.29 * o, round(0.68 + 0.10 * o, 3)], "face": 0,
                "force": [0, 0], "effort": 0.35 + 0.4 * (1 - o), "stance": "stand", "grip": "palm"}
    return _in_place("throw open", (x, y), 1.25, touch, hold=0.45)


def press(x, y, screen, body, times=1):
    """A button, a link, a title-bar button: one fingertip on exactly that point."""
    sl, st, sr, ground = screen
    h, w = body.h, body.w
    side = 1 if x + HAND_X * h + 0.5 * w <= sr else -1          # she stands on the side with room, facing back at it
    face = -side * 0.55
    on_ground = y >= ground - 0.92 * h
    fy = ground if on_ground else _clamp(y + 0.76 * h, st + h, ground)
    fx = _clamp(x + side * HAND_X * h, sl + 0.5 * w, sr - 0.5 * w)
    hx, hy = _clamp((x - fx) / h, -0.42, 0.42), (fy - y) / h
    near = "l" if hx > 0 else "r"
    total = 0.62 + 0.26 * (times - 1)

    def touch(k):
        t = k * total
        poke = max(0.0, math.sin(math.pi * _clamp((t - 0.26) / 0.24, 0, times) % math.pi)) if t < 0.26 + 0.24 * times else 0.0
        back = 0.045 * (1 - poke) * (1 if hx < 0 else -1)
        return {near: [round(hx + back, 3), round(hy, 3)], "face": face, "force": [1 if hx > 0 else -1, 0],
                "effort": 0.12, "stance": "stand", "grip": "finger"}
    return _in_place("press", (fx, fy), total, touch, grounded=on_ground, hold=0.36)


def drag(x0, y0, x1, y1, screen, body):
    """Something picked up and carried: she goes to it; the carrying is the mouse's (she travels beside it)."""
    a = press(x0, y0, screen, body)
    d = math.hypot(x1 - x0, y1 - y0)
    if d < 8:
        return a
    total = 0.45 + min(1.2, d / 900.0)
    side_dx = a.start[0] - x0
    s = lambda k: (lambda e: e * e * (3 - 2 * e))(max(0.0, min(1.0, (k * total - 0.35) / (total - 0.40))))   # noqa: E731

    def path(k):
        fx = _clamp(x1 + side_dx, screen[0] + 0.5 * body.w, screen[2] - 0.5 * body.w)
        fy = _clamp(a.start[1] + (y1 - y0), screen[1] + body.h, screen[3])
        return ((fx - a.start[0]) * s(k), (fy - a.start[1]) * s(k))
    hold = dict(a.at(0.2).touch, grip="grab")
    return _in_place("carry", a.start, total, lambda k: hold, path=path, hold=0.35)


def scroll(rect, amount, screen, body):
    """Scrolling: hand over hand down the page's edge, like hauling a rope. amount > 0 = the page comes down (up-scroll)."""
    l, t, r, b = rect
    h = body.h
    side = 1 if r + 0.5 * body.w <= screen[2] else -1
    x = r + HAND_X * h if side > 0 else r - HAND_X * h
    y = _clamp((t + b) / 2 + 0.6 * h, screen[1] + h, screen[3])
    face = -side
    notches = abs(amount) / 120.0 if abs(amount) >= 60 else abs(amount)       # wheel units or notches
    n = max(1, min(3, round(notches / 3.0) or 1))
    dy = -0.20 if amount > 0 else 0.20
    base = 0.74 if amount > 0 else 0.52
    spec = {"l": [HAND_X * face, base], "r": [HAND_X * face, base], "face": face, "force": [0, -1 if amount > 0 else 1],
            "effort": 0.35, "stance": "stand" if y >= screen[3] - 2 else "fly", "grip": "grab",
            "repeat": {"dx": 0, "dy": dy, "hz": 1.7}}
    return _in_place("hand over hand", (x, y), 0.35 + 0.42 * n, lambda k: spec, grounded=y >= screen[3] - 2, hold=0.30)


# ---- playing with things: hers to choose (interact_with_window, idle life) -------------------------------------------
PLAY = ("lean", "knock", "peek", "hang", "wipe", "nudge", "tap_foot_on", "hold_up")


def play(how, rect, screen, body):
    """Something she does TO a window for its own sake. The window is where it was afterwards."""
    l, t, r, b = rect
    sl, st, sr, ground = screen
    h, w = body.h, body.w
    side = -1 if l - sl >= sr - r else 1                       # the side with more room
    if (l - sl if side < 0 else sr - r) < 0.75 * w:
        return None
    face, edge = -side, (l if side < 0 else r)
    y_hand = _reach_from_ground(rect, ground, h)
    standing = y_hand is not None
    x = edge + side * HAND_X * h
    y = ground if standing else _clamp((t + b) / 2 + 0.62 * h, st + h, ground)
    hi = y_hand + 0.06 if standing else 0.72
    if how == "lean":
        return _in_place("lean", (x, y), 6.0, lambda k: {"l" if face > 0 else "r": [HAND_X * face, round(hi, 3)], "face": face * 0.35,
                         "force": [face, 0], "effort": 0.15, "stance": "stand", "grip": "palm"}, grounded=standing)
    if how == "knock":
        return _in_place("knock", (x, y), 1.9, lambda k: {"l" if face > 0 else "r": [(HAND_X + 0.02) * face, round(hi + 0.06, 3)], "face": face * 0.8,
                         "force": [face, 0], "effort": 0.15, "stance": "stand", "grip": "grab",
                         **({"repeat": {"dx": -0.07 * face, "dy": 0, "hz": 3.2}} if k < 0.62 else {})}, grounded=standing)
    if how == "wipe":
        return _in_place("wipe", (x, y), 3.4, lambda k: {"l" if face > 0 else "r": [(HAND_X - 0.02) * face, round(hi - 0.08, 3)], "face": face * 0.8,
                         "force": [face, 0], "effort": 0.2, "stance": "stand", "grip": "palm",
                         "repeat": {"dx": 0, "dy": 0.22, "hz": 1.5}}, grounded=standing)
    if how == "nudge":
        a = move(rect, (l + 26 * face, t), screen, body)
        if a is None:
            return None
        inner = a.fn

        def fn(tm):                                            # there and back: it springs back when she lets go
            m = inner(tm)
            if m.phase == "let go" and m.rect:
                m.rect = rect
            return m
        return Act("nudge", a.start, a.total, fn, a.grounded)
    if how == "hang" and b + 1.0 * h <= ground:
        return _in_place("hang", (_clamp((l + r) / 2, l + w, r - w), b + 1.0 * h), 5.0,
                         lambda k: {"l": [0.13, 1.0], "r": [-0.13, 1.0], "face": 0, "force": [0, -1], "effort": 0.3,
                                    "stance": "hang", "grip": "grab"})
    if how == "hold_up" and b + 0.9 * h <= ground:
        return _in_place("hold up", (_clamp((l + r) / 2, l + w, r - w), b + OVERHEAD * h), 3.2,
                         lambda k: {"l": [0.15, OVERHEAD], "r": [-0.15, OVERHEAD], "face": 0.45, "force": [0, 1], "effort": 0.8,
                                    "stance": "under", "grip": "palm"}, after="p_wipe_brow")
    if how == "peek":
        return _in_place("peek", (edge + side * 0.20 * h, y), 3.6,
                         lambda k: {"l": [0.20 * face, round(hi + 0.04, 3)], "r": [0.20 * face, round(hi - 0.08, 3)], "face": face * 0.5,
                                    "force": [face, 0], "effort": 0.3, "stance": "stand", "grip": "grab"}, grounded=standing)
    return None


# ---- one entry -------------------------------------------------------------------------------------------------------
def plan(tool, args, rect, screen, body):
    """The physical way to do `tool`, or None. rect: the window's rect (None when there is none)."""
    try:
        if tool == "move_window" and rect:
            return move(rect, (int(args["x"]), int(args["y"])), screen, body)
        if tool == "resize_window" and rect:
            return stretch(rect, (int(args["w"]), int(args["h"])), screen, body)
        if tool == "minimize_window" and rect:
            return put_away(rect, screen, body)
        if tool == "maximize_window" and rect:
            return throw_open(rect, screen, body)
        if tool == "restore_window":
            return bring_up(rect if rect and rect[0] > -30000 else None, screen, body)
        if tool in ("click_coords", "double_click_coords"):
            return press(int(args["x"]), int(args["y"]), screen, body, 2 if tool.startswith("double") else 1)
        if tool == "drag_and_drop":
            return drag(int(args["from_x"]), int(args["from_y"]), int(args["to_x"]), int(args["to_y"]), screen, body)
        if tool == "scroll" and rect:
            return scroll(rect, float(args.get("amount") or -3), screen, body)
    except (KeyError, TypeError, ValueError):
        return None
    return None
