"""How an action is done with a body (core/physical.py): she holds the real edge the whole way, stands where there is
room, lands the window exactly, and nothing jumps."""
import math

import pytest

from core import physical as ph

SCREEN = (0, 0, 1920, 1040)
BODY = ph.Body(115, 218)
WIN = (600, 420, 1200, 1000)


def film(act, dt=1 / 60):
    t, out = 0.0, []
    while True:
        m = act.at(t)
        out.append((t, m))
        if m.done:
            return out
        t += dt
        assert t < 12, "an act always ends"


def hand(m, k="l"):
    """Where that hand is on the screen."""
    x, y = m.touch[k]
    return m.feet[0] + x * BODY.h, m.feet[1] - y * BODY.h


@pytest.mark.parametrize("dest,kind,edge", [
    ((900, 420), "push", 0), ((200, 420), "push", 2),
    ((610 - 560, 420), "push", 2), ((1290, 420), "push", 0)])
def test_sideways_she_pushes_from_behind_standing_on_the_ground(dest, kind, edge):
    act = ph.move(WIN, dest, SCREEN, BODY)
    assert act.kind == kind and act.grounded and act.start[1] == SCREEN[3]
    for _t, m in film(act):
        if m.touch:
            assert abs(hand(m)[0] - m.rect[edge]) < 1.5, "her palm is on the edge all the way"
    assert film(act)[-1][1].rect[:2] == dest


def test_with_no_room_behind_it_she_pulls():
    act = ph.move((40, 420, 640, 1000), (700, 420), SCREEN, BODY)
    assert act.kind == "pull"
    m = act.at(1.0)
    assert m.touch["grip"] == "grab" and m.touch["stance"] == "brace"
    assert m.touch["force"][0] * m.touch["face"] < 0, "she leans away from it"


def test_up_she_lifts_and_down_she_hangs_on_it():
    up, down = ph.move((600, 300, 1000, 560), (600, 60), SCREEN, BODY), ph.move((600, 60, 1000, 320), (600, 400), SCREEN, BODY)
    assert (up.kind, down.kind) == ("lift", "haul")
    for act in (up, down):
        for _t, m in film(act):
            if m.touch and m.feet[1] < SCREEN[3]:
                assert abs(hand(m)[1] - m.rect[3]) < 1.5
    assert ph.move((0, 300, 1920, 1030), (0, 100), SCREEN, BODY) is not None, "no room below: from the side"


def test_heavy_is_slow_and_goes_in_heaves_light_glides():
    light, heavy = ph.heaviness((0, 0, 300, 200), SCREEN), ph.heaviness((0, 0, 1700, 1000), SCREEN)
    assert light < 0.3 < 0.8 < heavy
    assert ph.travel_time(500, heavy) > 1.4 * ph.travel_time(500, light)
    for w in (light, heavy):
        p = [ph.progress(k / 200, w) for k in range(201)]
        assert p[0] == 0 and p[-1] == 1 and all(b >= a - 1e-9 for a, b in zip(p, p[1:])), "it never slides back"
    v = [ph.progress((k + 1) / 200, heavy) - ph.progress(k / 200, heavy) for k in range(200)]
    peaks = sum(1 for a, b, c in zip(v, v[1:], v[2:]) if b > a and b > c)
    assert peaks >= 3, "it goes in heaves"


ACTS = {
    "push": lambda: ph.move(WIN, (1000, 420), SCREEN, BODY),
    "push flying": lambda: ph.move((600, 60, 1000, 320), (1000, 60), SCREEN, BODY),
    "stretch": lambda: ph.stretch(WIN, (900, 580), SCREEN, BODY),
    "squeeze": lambda: ph.stretch(WIN, (400, 580), SCREEN, BODY),
    "taller": lambda: ph.stretch((600, 100, 1000, 400), (400, 600), SCREEN, BODY),
    "put away": lambda: ph.put_away(WIN, SCREEN, BODY),
    "bring up": lambda: ph.bring_up(WIN, SCREEN, BODY),
    "bring up from nowhere": lambda: ph.bring_up(None, SCREEN, BODY),
    "throw open": lambda: ph.throw_open(WIN, SCREEN, BODY),
    "press": lambda: ph.press(1180, 436, SCREEN, BODY),
    "press twice low": lambda: ph.press(700, 980, SCREEN, BODY, 2),
    "press in the corner": lambda: ph.press(1915, 5, SCREEN, BODY),
    "drag": lambda: ph.drag(400, 900, 900, 500, SCREEN, BODY),
    "scroll": lambda: ph.scroll(WIN, -600, SCREEN, BODY),
    **{h: (lambda h=h: ph.play(h, WIN, SCREEN, BODY)) for h in ("lean", "knock", "peek", "wipe", "nudge")},
    "hang": lambda: ph.play("hang", (600, 100, 1000, 500), SCREEN, BODY),
    "hold up": lambda: ph.play("hold_up", (600, 100, 1000, 500), SCREEN, BODY),
}


@pytest.mark.parametrize("name", ACTS)
def test_nothing_jumps_and_she_stays_on_the_screen(name):
    act = ACTS[name]()
    assert act is not None
    steps = film(act)
    assert steps[0][1].feet == pytest.approx(act.start)
    for (_a, p), (_b, q) in zip(steps, steps[1:]):
        assert math.dist(p.feet, q.feet) < 48, "a body does not teleport"
        if p.rect and q.rect and name != "nudge":
            assert max(abs(x - y) for x, y in zip(p.rect, q.rect)) < 48
    for _t, m in steps:
        assert -5 <= m.feet[0] <= SCREEN[2] + 5 and BODY.h * 0.5 <= m.feet[1] <= SCREEN[3] + 1
        if m.touch:
            for k in "lr":
                p = m.touch.get(k)
                assert p is None or (abs(p[0]) <= 0.43 and 0.05 <= p[1] <= 1.05), "within the drawn area"
            assert 0 <= m.touch["effort"] <= 1.2
    hold = getattr(act, "hold", None)
    assert hold is None or 0 < hold < act.total


def test_a_fingertip_lands_on_the_button():
    for x, y in ((1180, 436), (300, 1000), (960, 500)):
        act = ph.press(x, y, SCREEN, BODY)
        m = act.at(act.hold)
        near = "l" if m.touch.get("l") else "r"
        hx, hy = hand(m, near)
        assert math.hypot(hx - x, hy - y) < 0.05 * BODY.h + 2


def test_a_window_only_played_with_ends_where_it_was():
    assert film(ph.play("nudge", WIN, SCREEN, BODY))[-1][1].rect == WIN


def test_nothing_physical_is_said_not_faked():
    assert ph.move(WIN, (605, 422), SCREEN, BODY) is None
    assert ph.play("hang", (600, 300, 1000, 1000), SCREEN, BODY) is None
    assert ph.play("lean", (0, 0, 1920, 1040), SCREEN, BODY) is None
    assert ph.plan("write_file", {}, WIN, SCREEN, BODY) is None
    assert ph.plan("move_window", {"x": "?"}, WIN, SCREEN, BODY) is None


def test_the_action_itself_still_runs_once_and_decides_the_result():
    import embodiment

    class Hands(embodiment.Renderer):
        def __init__(self, did):
            self.did, self.calls = did, []

        def physical(self, name, args, handle=None, point=None, timeout=20.0):
            self.calls.append(("physical", name, handle))
            return self.did

        def reach(self, x, y, g, timeout=15.0):
            self.calls.append(("reach", g))
            return True

    class Probes(embodiment.DesktopProbes):
        def window_rect(self, h): return WIN
        def element_rect(self, h, e): return (610, 500, 700, 530)
        def cursor(self): return (0, 0)

    for did in (True, False):
        r, runs = Hands(did), []
        p = embodiment.Performer(r, Probes(), status_delay=None)
        out = p.perform("move_window", {"window_handle": 7, "x": 900, "y": 420}, lambda: runs.append(1) or {"ok": True, "verified": True})
        assert runs == [1] and out == {"ok": True, "verified": True}
        assert r.calls[0] == ("physical", "move_window", 7)
        assert (("reach", "arrange") in r.calls) is (not did), "she walks over and gestures only when it was not done by hand"
