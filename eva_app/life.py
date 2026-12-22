"""When nobody needs her: idle life (life.py), predictive help (predictive.py), proactive
suggestions and commentary. All GUI-thread timers."""
import random
import time

import config
import logger

log = logger.get_logger("__main__")


def install(ctx):
    import activities as _activities
    import desktop_control as dc
    import idle_behavior
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QCursor as _QCursor
    from PySide6.QtWidgets import QApplication
    app, avatar, agent, runtime = ctx.app, ctx.avatar, ctx.agent, ctx.runtime

    # ---- idle life (GUI-thread timers) ------------------------------------------------------
    idle_behavior.start_input_listeners()
    # ---- her own life when nobody needs her (life.py) ---------------------------------
    import life as life_mod
    from PySide6.QtCore import QTimer as _QT

    class BodyFacade:
        def sit_on(self, edge_y, x, hwnd):
            avatar.sit_on(edge_y, x, hwnd)

        def sit_here(self):
            avatar.sit_here()

        def stand_up(self):
            avatar.stand_up()

        def get_down(self):
            avatar.get_down()

        def stroll(self):
            avatar.walk_along_taskbar()

        def gesture(self, name):
            avatar.play(name, loop=False)

        def set_activity(self, name):
            avatar.set_activity(name)

        def wave(self, delay_ms=0):
            _QT.singleShot(int(delay_ms), lambda: avatar.play("p_wave", loop=False))

        def state(self):
            b = avatar.body()
            return {"sitting": b["sitting"], "airborne": b["airborne"], "perched_on": b["perched_on"],
                    "walking": avatar._walk_target is not None or b["held"], "placed": b.get("placed", False),
                    "held": b["held"]}

        # ---- Phase 2 (drive_guard.DriveExecutor): her own moves, always vetted first ----------------
        def walk_to(self, x_centre, speed):
            avatar.walk_to(int(x_centre), QApplication.primaryScreen().availableGeometry().bottom(), speed=int(speed))

        def halt(self):
            avatar.halt_walk()

        def perch_on(self, x_centre, edge_y, hwnd):
            """Phase 5: fly to the top edge of a window and sit on it (she rides along; drive_guard watches it)."""
            avatar.sit_on(int(edge_y), int(x_centre), hwnd)

        def look_at(self, x, y, ms):
            pass            # the page's presence layer follows the cursor itself (attention_tick below)

        def run_around(self):
            return avatar.run_around()

        def patrol(self):
            start_patrol()

        def watch(self, rect):
            avatar.watch_video(rect)

        def stop_watching(self):
            avatar.stop_watching()

        def head(self):
            return avatar.x() + avatar.width() // 2, avatar.y() + int(avatar.height() * 0.15)

        def size(self):
            return avatar.width(), avatar.height()

    class LifeProbes:
        def idle_seconds(self):
            return idle_behavior.get_idle_seconds()["idle_seconds"]

        def busy(self):
            return agent.busy or runtime.queued() > 0 or _activities.manager().current is not None

        def cursor(self):
            p = _QCursor.pos()
            return p.x(), p.y()

        def hour(self):
            return time.localtime().tm_hour

        def foreground(self):
            return dc.get_foreground_app().get("handle")

        def video_window(self):
            fg = dc.get_foreground_app()
            import media
            if not fg.get("handle") or not media.is_playing(fg["handle"]):
                return None
            r = dc.get_window_rect(fg["handle"])
            return (fg["handle"], (r["left"], r["top"], r["right"], r["bottom"])) if r else None

        def ground(self):
            return QApplication.primaryScreen().availableGeometry().bottom()

        def boredom(self):
            return boredom_level()

        def patrol_due(self):
            import patrol as _patrol
            return (config.PATROL and boredom_level() >= 2 and _patrol.patrol().due() and not _busy()
                    and self.idle_seconds() >= 15 and not runtime.pending_offer and not _fullscreen_now())

        def perch_spots(self):
            spots = []
            for w in dc.list_windows().get("windows", [])[:30]:
                r = dc.get_window_rect(w["handle"])
                if not r or r["top"] <= 0 or r["right"] - r["left"] < 300:
                    continue
                import avatar_ui as _ui
                if _ui._window_iconic(w["handle"]):
                    continue
                spots.append((w["handle"], r["top"], r["left"], r["right"]))
            return spots

    class WorldProbes:
        """Read-only probes for world_sensor.WorldSensor (Phase 1). Nothing here
        focuses, clicks, types into or moves a window -- the world is scenery."""

        def __init__(self):
            self._own = {}

        def cursor(self):
            p = _QCursor.pos()
            return p.x(), p.y()

        @staticmethod
        def _dpr():
            try:
                return float(QApplication.primaryScreen().devicePixelRatio() or 1.0)
            except Exception:
                return 1.0

        def _logical(self, l, t, r, b):
            """Win32 gives physical pixels; the cursor and her own geometry are Qt (logical) pixels.
            Mixing them at 125 % scaling made every maximised window look full-screen (manager review)."""
            k = self._dpr()
            return int(l / k), int(t / k), int(r / k), int(b / k)

        def screen(self):
            g = QApplication.primaryScreen().geometry()      # the whole monitor, taskbar included
            return g.width(), g.height()

        def ground(self):
            return QApplication.primaryScreen().availableGeometry().bottom()

        def eva_rect(self):
            g = avatar.geometry()
            return g.left(), g.top(), g.right(), g.bottom()

        def idle_seconds(self):
            return idle_behavior.get_idle_seconds()["idle_seconds"]

        def typing_rate(self):
            return idle_behavior.get_typing_rate()

        def foreground(self):
            fg = dc.get_foreground_app()
            title = fg.get("title") or ""
            rect = None
            handle = fg.get("handle")
            if handle:
                try:
                    import ctypes
                    from ctypes import wintypes
                    u = ctypes.windll.user32
                    r = wintypes.RECT()
                    if u.GetWindowRect(ctypes.c_void_p(int(handle)), ctypes.byref(r)):
                        rect = self._logical(r.left, r.top, r.right, r.bottom)
                except Exception:
                    rect = None
            return {"title": title, "rect": rect, "hwnd": handle}

        @staticmethod
        def kind(hwnd):
            """Windows' own signals for what the window is doing (win_signals.py) -- no app names."""
            import win_signals
            return win_signals.kind_of(hwnd)

        @staticmethod
        def hidden(hwnd):
            """Reads only: minimised or cloaked (UWP windows on other desktops keep a title) -- no scenery."""
            try:
                import ctypes
                u = ctypes.windll.user32
                if u.IsIconic(ctypes.c_void_p(hwnd)):
                    return True
                cloaked = ctypes.c_int(0)
                ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 14, ctypes.byref(cloaked),
                                                           ctypes.sizeof(cloaked))
                return bool(cloaked.value)
            except Exception:
                return False

        def windows(self):
            import pygetwindow as gw
            out = []
            try:
                windows = gw.getAllWindows()
            except Exception:
                return out
            for w in windows:
                try:
                    title = (w.title or "").strip()
                    if not title:
                        continue
                    hwnd = int(w._hWnd)
                    if hwnd not in self._own:
                        self._own[hwnd] = bool(dc.is_own_window(hwnd))
                    if self._own[hwnd]:
                        continue
                    out.append((hwnd, title, self._logical(int(w.left), int(w.top), int(w.left) + int(w.width),
                                                           int(w.top) + int(w.height))))
                except Exception:
                    continue
            return out

    # ---- boredom: how long nobody has needed her ----------------------------------------------
    def boredom_level():
        if agent.busy or runtime.queued():
            return 0
        quiet = time.time() - max(getattr(runtime, "last_person_at", 0.0), getattr(agent, "last_done_at", 0.0) or 0.0)
        return 0 if quiet < 180 else 1 if quiet < 480 else 2 if quiet < 1200 else 3

    def _fullscreen_now():
        try:
            return idle_behavior.is_fullscreen_app_active()
        except Exception:
            return False

    # ---- patrol: looking around the PC for inefficiencies, offering to fix them (patrol.py) -------
    def start_patrol():
        import threading as _th
        import patrol as _patrol
        ctx.bridge.fire(lambda: avatar.play("p_peer", loop=False))      # hand over her eyes, looking about

        def work():
            f = _patrol.patrol().run()
            if not f:
                log.info("Patrol: nothing worth mentioning")
                return
            if f.get("info"):
                ctx.bridge.fire(lambda: avatar.show_text(f["text"]))
                return
            ctx.bridge.fire(lambda: avatar.play("p_checklist", loop=False))
            runtime.offer({"key": f["kind"], "label": f["label"], "task": f["task"], "source": "patrol"},
                          f["text"])
        _th.Thread(target=work, daemon=True, name="eva-patrol").start()

    life_mod.START_AFTER = config.IDLE_ANIMATION_START_SECONDS
    life_mod.NAP_AFTER = config.IDLE_NAP_SECONDS
    eva_life = life_mod.Life(BodyFacade(), LifeProbes())

    def idle_tick():
        if not config.IDLE_LIFE:
            return
        try:
            eva_life.tick()
        except Exception:
            log.exception("Idle life tick failed")

    # The human connection (web/avatar_3d.html presence layer): where the cursor is, and how bored
    # she is. Her eyes follow the cursor near her and meet the person's otherwise.
    last_cur = {"p": None}

    def attention_tick():
        if not config.PRESENCE:
            return
        try:
            p = _QCursor.pos()
            cur = (p.x(), p.y())
            prev, last_cur["p"] = last_cur["p"], cur
            moving = prev is not None and abs(cur[0] - prev[0]) + abs(cur[1] - prev[1]) > 4
            g = avatar.frameGeometry()
            hover = g.contains(p)
            hx, hy = g.center().x(), g.top() + int(g.height() * 0.15)
            near = abs(cur[0] - hx) < 700 and abs(cur[1] - hy) < 600
            if eva_life.napping:
                return
            if near or hover:
                avatar.attend(cur[0], cur[1], moving, hover)
            else:
                avatar.attend(hx, hy, False, False)          # far away: eye contact with the person
            avatar.set_boredom(boredom_level())
        except Exception:
            pass
    idle_timer = QTimer()
    idle_timer.timeout.connect(idle_tick)
    idle_timer.start(1000)
    glance_timer = QTimer()
    glance_timer.timeout.connect(attention_tick)
    glance_timer.start(120)
    app._eva_glance_timer = glance_timer

    # ---- the world she lives in (Phase 1): a compact sample ~8 times a second -----------------
    # QTimer, not a thread: QCursor.pos, widget geometry and runJavaScript must
    # all run on the GUI thread. Everything here is a read; the page only turns
    # her head toward what it sees.
    import world_sensor

    sensor = world_sensor.WorldSensor(WorldProbes())

    latest = {"world": None}

    def world_tick():
        if not config.EVA_WORLD:
            return
        try:
            latest["world"] = sensor.sample()
            avatar.set_world(latest["world"])
            perch_watch()
        except Exception:
            log.exception("world sample failed")

    world_timer = QTimer()
    world_timer.timeout.connect(world_tick)
    world_timer.start(int(1000 / max(1, config.EVA_WORLD_HZ)))
    app._eva_world_timer = world_timer

    # ---- music (Phase 4): the PC's sound analysed on a background thread --------------------
    # The listener thread captures and analyses (numbers only, nothing recorded); this GUI-thread
    # timer just reads its latest state and tells the page. While nothing plays, only the change
    # to "stopped" is sent -- the page treats silence from Python as stopped anyway.
    import music

    music_listener = music.MusicListener()
    if config.EVA_MUSIC and music_listener.start():
        sent = {"playing": False}

        def music_tick():
            try:
                st = music_listener.latest()
                if st is None:
                    return
                if st["playing"] or sent["playing"]:
                    avatar.set_music(st)
                sent["playing"] = bool(st["playing"])
            except Exception:
                log.exception("music state failed")

        music_timer = QTimer()
        music_timer.timeout.connect(music_tick)
        music_timer.start(int(1000 / max(1, config.EVA_MUSIC_HZ)))
        app._eva_music_timer = music_timer
        app._eva_music_listener = music_listener
    # ---- inner state and choosing what to do (Phase 2) -----------------------------------------
    # The page owns the drives and the choice; anything that must move her window arrives as an intent
    # (wander / sit / corner). drive_guard re-checks every rule against the real cursor, the foreground
    # window and her body, then uses the existing walk / sit. With drives on, the scripted idle picks in
    # life.py are retired so the two systems never fight.
    import drive_guard

    eva_life.drives = bool(config.EVA_DRIVES and config.EVA_WORLD)

    class DriveProbes:
        def cursor(self):
            p = _QCursor.pos()
            return p.x(), p.y()

        def work_rect(self):
            """The active window's working area. A maximised window is nearly the whole screen: keeping clear of
            all of it would pin her in place all day, so then only the cursor (checked separately) counts."""
            w = (latest["world"] or {}).get("window") or {}
            r = w.get("rect")
            if not r:
                return None
            g = QApplication.primaryScreen().geometry()
            area = max(1, g.width() * g.height())
            if (r[2] - r[0]) * (r[3] - r[1]) >= 0.85 * area:
                return None
            return tuple(r)

        def eva_rect(self):
            g = avatar.geometry()
            return g.left(), g.top(), g.right(), g.bottom()

        def ground(self):
            return QApplication.primaryScreen().availableGeometry().bottom()

        def screen_rect(self):
            g = QApplication.primaryScreen().geometry()
            return g.left(), g.top(), g.right(), g.bottom()

        def focus(self):
            return bool((latest["world"] or {}).get("focus"))

        def windows(self):
            """The world sample's compact window list (rects, ids, active flag; no titles)."""
            return list((latest["world"] or {}).get("windows") or [])

        def busy(self):
            return LifeProbes().busy()

        def napping(self):
            return eva_life.napping

    drive_exec = drive_guard.DriveExecutor(BodyFacade(), DriveProbes(), clear=config.EVA_DRIVE_CLEAR_PX)

    def perch_watch():
        """Phase 5: on every world sample, a window she sits on that moved, closed or became active (or a person
        who starts to concentrate / a cursor that comes close) sends her hopping down to the taskbar."""
        if not (config.EVA_WINDOW_PLAY and config.EVA_DRIVES):
            return
        try:
            why = drive_exec.check_perch()
            if why:
                log.info(f"She hops down from the window she sat on ({why})")
        except Exception:
            log.exception("perch check failed")

    # Now and then, while nobody needs her, she does something physical with a window that is not in use: leans on it,
    # knocks, peeks round it, wipes it. Never the active one, never near the cursor, never in focus mode; nothing of
    # the person's moves (core/physical.play; "nudge" only when asked).
    play_state = {"next": time.time() + random.uniform(120, 300)}

    def window_play_tick():
        w = latest["world"] or {}
        if not (config.EVA_WINDOW_PLAY and config.EVA_DRIVES and getattr(config, "PHYSICAL_BODY", True)) \
                or time.time() < play_state["next"]:
            return
        if w.get("focus") or w.get("full") or LifeProbes().busy() or eva_life.napping or avatar.is_sitting() \
                or avatar.placed_recently() or avatar._walk_target is not None or avatar._act is not None:
            return
        play_state["next"] = time.time() + random.uniform(150, 420)
        p = _QCursor.pos()
        free = [x for x in (w.get("windows") or []) if not x.get("active") and x.get("id") and x.get("rect")
                and not (x["rect"][0] - 150 <= p.x() <= x["rect"][2] + 150
                         and x["rect"][1] - 150 <= p.y() <= x["rect"][3] + 150)]
        random.shuffle(free)
        for x in free[:3]:
            for how in random.sample(["lean", "knock", "peek", "wipe", "hang"], 5):
                try:
                    if avatar.play_with_window(int(x["id"]), how):
                        log.info(f"She plays with a window: {how}")
                        return
                except Exception:
                    log.exception("window play failed")
                    return

    play_timer = QTimer()
    play_timer.timeout.connect(window_play_tick)
    play_timer.start(5000)
    app._eva_play_timer = play_timer

    def drives_got(items):
        for it in items[:4]:
            try:
                res = drive_exec.handle(it)
                if not res["ok"]:
                    log.info(f"Drive intent {it.get('kind')} refused: {res['reason']}")
                avatar.drive_result(res)
            except Exception:
                log.exception("drive intent failed")

    def drives_tick():
        if not (config.EVA_DRIVES and config.EVA_WORLD):
            return
        try:
            drive_exec.guard_walk()
            avatar.poll_drive_intents(drives_got)
        except Exception:
            log.exception("drives tick failed")

    drives_timer = QTimer()
    drives_timer.timeout.connect(drives_tick)
    drives_timer.start(250)
    app._eva_drives_timer = drives_timer

    # ---- the mind (Phase 5, mind.py): a slow loop with the language model ---------------------------------
    # Every 60-120 s (or on a notable event, never more than once a minute) a small fast model reads a ~10-line
    # whitelisted summary (no titles, no clipboard, no file names) and answers mood + intention + maybe one line.
    # The model call is on a worker thread; this timer only feeds it a snapshot and applies what came back (GUI
    # thread). Mood -> the feeling system; intention -> the page's selector weights; the line is spoken only when
    # mind.Mind.speak_block allows it. Nothing here moves her body or touches a window.
    import mind as mind_mod

    drives_seen = {}

    def mind_mood(word):
        f = getattr(ctx, "feeling", None)
        if f is not None:
            f.felt(word)

    def mind_say(text):
        sp = getattr(ctx, "speaker", None)
        if sp is not None:
            sp.say(text)
        else:
            avatar.show_text(text)

    eva_mind = mind_mod.Mind(mind_mood, lambda name, ttl: avatar.set_intention(name, ttl), mind_say)

    def mind_tick():
        if not (config.EVA_MIND and config.EVA_WORLD) or latest["world"] is None:
            return
        try:
            avatar.read_drives(drives_seen.update)
            listener = getattr(app, "_eva_music_listener", None)
            music_on = bool(listener is not None and (listener.latest() or {}).get("playing"))
            snap = mind_mod.snapshot_from(latest["world"], busy=bool(LifeProbes().busy() or eva_life.napping),
                                          music=music_on, drives=dict(drives_seen))
            eva_mind.step(snap)
        except Exception:
            log.exception("mind tick failed")

    mind_timer = QTimer()
    mind_timer.timeout.connect(mind_tick)
    mind_timer.start(5000)
    app._eva_mind_timer = mind_timer

    # Predictive help (predictive.py): offers what the person usually opens at this
    # time. Off unless switched on (tray > Settings > Initiative); never money.
    import predictive
    import idle_behavior as _idle

    def _exe_of(handle):
        import psutil
        pid = dc._window_pid(int(handle))
        return psutil.Process(pid).exe() if pid else None

    def _fullscreen(handle):
        r = dc.get_window_rect(handle)
        if not r or not r.get("ok", True):
            return False
        for m in dc.get_screen_size().get("monitors", []):
            if r["left"] <= m["left"] and r["top"] <= m["top"] and r["right"] >= m["left"] + m["width"] \
                    and r["bottom"] >= m["top"] + m["height"]:
                return True
        return False

    def _busy():
        from activities import MANAGER as _am
        return bool(agent.busy or runtime.paused or runtime.queued() or runtime.pending_offer
                    or (_am["m"] is not None and _am["m"].current is not None))

    def _fg():
        f = dc.get_foreground_app()
        return f.get("handle"), f.get("title") or ""

    def _browser_exe(args):
        try:
            return _exe_of(args.get("window_handle")) if args.get("window_handle") else None
        except Exception:
            return None
    agent.tool_observers.append(lambda name, args, result: predictive.routines().observe_tool(
        name, args, result, browser_exe=_browser_exe(args or {})) if name == "navigate_browser" else None)
    routine_watcher = predictive.Watcher(
        predictive.routines(), foreground=_fg, exe_of=_exe_of, own=dc.is_own_window,
        idle_seconds=lambda: _idle.get_idle_seconds()["idle_seconds"], busy=_busy, fullscreen=_fullscreen,
        offer=lambda r, text: runtime.offer(r, text)).start()
    app._eva_routines = routine_watcher

    suggestion_timer = QTimer()
    last_suggestion = {"t": 0.0}

    def suggestion_tick():
        if not config.PROACTIVE_SUGGESTIONS or agent.busy:
            return
        if time.time() - last_suggestion["t"] < config.SUGGESTION_MIN_GAP_SECONDS:
            return
        msg = idle_behavior.check_for_suggestion()
        if msg:
            from core.plain import plain
            avatar.show_text(plain(msg))
            last_suggestion["t"] = time.time()
    suggestion_timer.timeout.connect(suggestion_tick)
    suggestion_timer.start(config.SUGGESTION_CHECK_INTERVAL_SECONDS * 1000)

    commentary_timer = QTimer()
    fg = {"title": None, "since": 0.0, "last": 0.0, "seen": set()}

    def commentary_tick():
        if not config.PROACTIVE_COMMENTARY_ENABLED or agent.busy:
            return
        title = (dc.get_foreground_app().get("title") or "").strip()
        now = time.time()
        if title != fg["title"]:
            fg["title"], fg["since"] = title, now
            return
        if (not title or title in fg["seen"] or now - fg["since"] < config.COMMENTARY_DWELL_SECONDS
                or now - fg["last"] < config.COMMENTARY_MIN_GAP_SECONDS):
            return
        fg["seen"].add(title)
        fg["last"] = now
        runtime.submit(f"The person has been in a window titled {title!r} for a little while.", "observation")
    commentary_timer.timeout.connect(commentary_tick)
    commentary_timer.start(5000)

    ctx.timers += [idle_timer, glance_timer, world_timer, drives_timer, mind_timer, suggestion_timer, commentary_timer]
