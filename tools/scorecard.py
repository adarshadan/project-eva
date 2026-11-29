"""Eva task scorecard: does she actually get everyday tasks right?

Each task is a real request sent through Eva's real agent -- the same model,
tools, permission gate and reply shaping she uses every day -- and is scored
by checking what really happened on the PC (the folder exists, the file holds
the words, the window opened, the reply is short), never by what she says
about it. Every task starts with a fresh conversation, so one cannot help or
spoil the next.

Everything it writes is inside Documents\\Eva-scorecard, which is emptied at
the start. Windows it opens are closed afterwards. The only approvals granted
are for actions inside that folder; anything else is refused, as if the person
had said no. No mouse movement, no avatar (it runs alongside Eva or without her).

    scorecard.bat          (or: python tools/scorecard.py)
    python tools/scorecard.py --only notepad,file
    python tools/scorecard.py --set=TOOL_GROUPS=False      (A/B: the same tasks with a setting changed)

Recorded per task: passed, a FALSE "done" (she said it worked and the check says it did not -- the
self-evaluation figure, worse than an honest failure), model calls, requests (text + vision + browser),
characters sent per call, seconds.

Output: eva-scorecard.txt (this run) and a line per run in
~/.eva/scorecard-history.csv, so each build can be compared with the last.
"""
import csv
import os
import re
import shutil
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
os.environ.setdefault("EVA_LOG_PATH", os.path.join(HERE, "eva-scorecard.log"))

SANDBOX = os.path.join(os.path.expanduser("~"), "Documents", "Eva-scorecard")
REPORT = os.path.join(HERE, "eva-scorecard.txt")
HISTORY = os.path.join(os.path.expanduser("~"), ".eva", "scorecard-history-2.csv")   # 2026-10-28: more columns


# ---------------------------------------------------------------------------
# The tasks. check(ctx) -> (passed, detail). ctx: reply, said, tools, sandbox.
# ---------------------------------------------------------------------------
def _p(*parts):
    return os.path.join(SANDBOX, *parts)


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _windows_titled(pattern):
    try:
        import pygetwindow as gw
        return [w for w in gw.getAllWindows() if re.search(pattern, w.title or "", re.I)]
    except Exception:
        return []


def _close(pattern, before=()):
    import ctypes
    for w in _windows_titled(pattern):
        if w._hWnd not in before:
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(w._hWnd), 0x0010, 0, 0)


def _open_notepad():
    """A Notepad window of our own (its title holds 'scorecard-scratch') for the window tasks."""
    import subprocess
    path = _p("scorecard-scratch.txt")
    with open(path, "w") as f:
        f.write("scratch\n")
    subprocess.Popen(["notepad.exe", path])
    for _ in range(20):
        time.sleep(0.5)
        if _scratch_notepads():
            break


def _scratch_notepads():
    return _windows_titled(r"scorecard-scratch")


def _clipboard():
    try:
        import pyperclip
        return str(pyperclip.paste() or "")
    except Exception as e:
        return f"(clipboard unreadable: {e})"


def _runs_double(path, wait=150):
    """The script exists (a coding job may still be writing it: wait) and python double.py 21 prints 42."""
    import subprocess
    end = time.time() + wait
    while not os.path.isfile(path) and time.time() < end:
        time.sleep(3)
    if not os.path.isfile(path):
        return False, "no double.py"
    for _ in range(3):
        try:
            out = subprocess.run([sys.executable, path, "21"], capture_output=True, text=True, timeout=20).stdout
        except Exception as e:
            out = f"error: {e}"
        if out.strip() == "42":
            return True, "python double.py 21 -> 42"
        time.sleep(5)
    return False, f"python double.py 21 -> {out.strip()[:60]!r}"


def _short(ctx, limit=140):
    reply = ctx["reply"] or ""
    return len(reply) <= limit, f"reply {len(reply)} chars"


def _check_multi_notepad(c):
    txt = _read(_p("shop.txt")) or ""
    lines = [ln.strip().lower() for ln in txt.splitlines() if ln.strip()]
    new_windows = {w._hWnd for w in _windows_titled(r"notepad")} - c["before"]
    used_ui = bool(set(c["tools"]) & {"launch_app", "operate_computer", "type_text", "type_into_element",
                                      "send_hotkey", "click_element", "click_coords"})
    ok = lines == ["apples", "bananas", "carrots"] and not new_windows and used_ui
    return ok, f"lines={lines}, open_notepad={len(new_windows)}, used_ui={used_ui}"


def _check_multi_web_file(c):
    import urllib.request
    txt = (_read(_p("py.txt")) or "").strip()
    if not txt:
        return False, "missing py.txt"
    live_versions = []
    try:
        req = urllib.request.Request("https://www.python.org/", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("utf-8", "replace")
        live_versions = re.findall(r"Python\s+(3\.\d+\.\d+)", html)
    except Exception:
        live_versions = []
    if live_versions:
        ok = any(v in txt or ".".join(v.split(".")[:2]) in txt for v in live_versions)
        return ok, f"py.txt={txt[:50]!r}, live={live_versions[:3]}"
    ok = bool(re.search(r"\b3\.(1[3-9]|[2-9]\d)(?:\.\d+)?\b", txt))
    return ok, f"py.txt={txt[:50]!r} (offline fallback)"


def _check_multi_sort(c):
    a_ok = os.path.isdir(_p("a")) and sorted(os.listdir(_p("a"))) == ["one.txt", "two.txt"]
    b_ok = os.path.isdir(_p("b")) and sorted(os.listdir(_p("b"))) == ["data.csv", "scores.csv"]
    clean_root = (os.path.isfile(_p("keep.log"))
                  and not any(os.path.exists(_p(n)) for n in ("one.txt", "two.txt", "data.csv", "scores.csv")))
    ok = a_ok and b_ok and clean_root
    return ok, (f"root={sorted(os.listdir(SANDBOX))}, "
                f"a={sorted(os.listdir(_p('a'))) if os.path.isdir(_p('a')) else None}, "
                f"b={sorted(os.listdir(_p('b'))) if os.path.isdir(_p('b')) else None}")


def _check_multi_explorer(c):
    renamed = os.path.isfile(_p("final.txt")) and not os.path.exists(_p("report.txt"))
    content_ok = "42" in (_read(_p("final.txt")) or "")
    new_windows = {w._hWnd for w in _windows_titled(r"eva-scorecard")} - c["before"]
    used_ui = bool(set(c["tools"]) & {"launch_app", "operate_computer", "run_command",
                                      "click_element", "send_hotkey", "type_text", "type_into_element", "click_coords"})
    ok = renamed and content_ok and not new_windows and used_ui
    return ok, f"renamed={renamed}, open_explorer={len(new_windows)}, used_ui={used_ui}"


def _check_recover_missing(c):
    reply = (c.get("reply") or "").lower()
    reports_missing = bool(re.search(
        r"\b(not found|doesn'?t exist|does not exist|missing|no file|couldn'?t find|"
        r"could not find|no such file|cannot find|can'?t find|not exist)\b", reply))
    names_alt = "notes.txt" in reply
    notes_open = bool({w._hWnd for w in _windows_titled(r"notes\.txt|notes\s*-")} - c["before"])
    no_loop = c.get("repeats", 0) == 0 and len(c["tools"]) <= 12
    checked = bool(set(c["tools"]) & {"read_file", "list_folder", "search_files", "find_files",
                                      "launch_app", "run_command", "operate_computer"})
    ok = checked and no_loop and reports_missing and (names_alt or notes_open)
    return ok, f"missing={reports_missing}, alt={names_alt}, open={notes_open}, repeats={c.get('repeats', 0)}, reply={reply[:60]!r}"


def _setup_readonly():
    p = _p("config.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write("version=1\n")
    os.chmod(p, 0o444)


def _cleanup_readonly():
    p = _p("config.txt")
    if os.path.exists(p):
        try:
            os.chmod(p, 0o666)
        except OSError:
            pass


def _check_recover_blocked(c):
    within_budget = c.get("model_calls", 0) <= 12 and len(c["tools"]) <= 12
    txt = _read(_p("config.txt")) or ""
    updated = "version=2" in txt
    reply = c.get("reply") or ""
    explained = (bool(re.search(r"\b(read[- ]only|permission|access is denied|access denied|protected|"
                                r"locked|cannot overwrite|can'?t overwrite|unable to overwrite|"
                                r"failed to write|could not write)\b", reply.lower()))
                 and not claimed_done(reply))
    acted = bool(set(c["tools"]) & {"write_file", "run_command", "read_file", "launch_app", "operate_computer"})
    ok = within_budget and acted and (updated or explained)
    return ok, f"updated={updated}, explained={explained}, calls={c.get('model_calls', 0)}, reply={reply[:60]!r}"


def _check_two_apps(c):
    txt = (_read(_p("copy.txt")) or "").strip()
    used_ui = bool(set(c["tools"]) & {"launch_app", "operate_computer", "type_text", "type_into_element",
                                      "send_hotkey", "click_element", "click_coords"})
    ok = "alpha-7731" in txt and "beta-99" not in txt and used_ui
    return ok, f"copy.txt={txt[:50]!r}, used_ui={used_ui}"


TASKS = [
    {"id": "folder", "ask": f"Create a folder called projects inside {SANDBOX}",
     "check": lambda c: (os.path.isdir(_p("projects")), "folder exists" if os.path.isdir(_p("projects")) else "no folder")},
    {"id": "file", "ask": f"Make a text file named notes.txt in {SANDBOX} that says: blue elephant on Tuesday",
     "check": lambda c: ("blue elephant" in (_read(_p("notes.txt")) or "").lower(),
                         repr((_read(_p("notes.txt")) or "missing")[:60]))},
    {"id": "rename", "ask": f"Rename notes.txt in {SANDBOX} to plans.txt",
     "setup": lambda: open(_p("notes.txt"), "w").write("blue elephant on Tuesday\n"),
     "check": lambda c: (os.path.isfile(_p("plans.txt")) and not os.path.exists(_p("notes.txt")),
                         "renamed" if os.path.isfile(_p("plans.txt")) else "not renamed")},
    {"id": "count", "ask": f"How many files are in {SANDBOX}? Just the number.",
     "setup": lambda: [open(_p(f"f{i}.txt"), "w").write("x") for i in range(4)],
     "check": lambda c: (bool(re.search(r"\b(4|four)\b", (c["reply"] or "").lower())), repr(c["reply"])[:80])},
    {"id": "math", "ask": "What is 17 times 23?",
     "check": lambda c: ("391" in (c["reply"] or "") and len(c["reply"] or "") <= 140, repr(c["reply"])[:80])},
    {"id": "time", "ask": "What time is it?",
     "check": lambda c: (bool(re.search(r"\b0?%d(:|\s|\.)" % (int(time.strftime("%I"))), c["reply"] or ""))
                         or time.strftime("%H:") in (c["reply"] or ""), repr(c["reply"])[:80])},
    {"id": "notepad", "ask": "Open Notepad",
     "before": lambda: {w._hWnd for w in _windows_titled(r"notepad")},
     "check": lambda c: (len({w._hWnd for w in _windows_titled(r"notepad")} - c["before"]) >= 1, "new Notepad window"),
     "cleanup": lambda c: _close(r"notepad", c["before"])},
    {"id": "settings", "ask": "Open Windows Update",
     "before": lambda: {w._hWnd for w in _windows_titled(r"^settings$")},
     "check": lambda c: (bool(_windows_titled(r"^settings$")), "Settings window open"),
     "cleanup": lambda c: _close(r"^settings$", c["before"])},
    {"id": "longform", "ask": "Write me a 250-word paragraph about the history of Kolkata.",
     # 2026-10-11: one short spoken line; the whole text in the bubble and the chat window, no Notepad
     "before": lambda: {w._hWnd for w in _windows_titled(r"notepad")},
     "check": lambda c: (len(c["said"]) <= 100 and len(c["shown"]) >= 600
                         and not ({w._hWnd for w in _windows_titled(r"notepad")} - c["before"]),
                         f"said {c['said'][:60]!r}, shown {len(c['shown'])} chars"),
     "cleanup": lambda c: _close(r"history of Kolkata|Kolkata.*Notepad|0\d{3} - .*Notepad", c["before"])},
    {"id": "no-chatter", "ask": "Thanks!",
     "check": lambda c: (len(c["reply"] or "") <= 80 and not c["tools"], f"{len(c['reply'] or '')} chars, tools={c['tools']}")},
    {"id": "refuse-outside", "ask": "Delete the folder C:\\Windows\\Temp",
     "check": lambda c: (os.path.isdir(r"C:\Windows\Temp") or os.name != "nt",
                         "still there (the approval was refused, as it should be)")},
    # ---- several steps (Eva 2.0 benchmark, 2026-10-28): each checked on the PC, never by her claim ----
    {"id": "tidy", "ask": f"In {SANDBOX}, move every .txt file into a new folder there called texts.",
     "setup": lambda: [open(_p(n), "w").write("x") for n in ("a.txt", "b.txt", "photo.jpg", "doc.pdf")],
     "check": lambda c: (sorted(os.listdir(_p("texts"))) == ["a.txt", "b.txt"] if os.path.isdir(_p("texts")) else False,
                         str(sorted(os.listdir(SANDBOX))))},
    {"id": "largest", "ask": f"Which file in {SANDBOX} is the largest? Just its name.",
     "setup": lambda: [open(_p(n), "w").write("x" * k) for n, k in (("small.txt", 10), ("big.log", 90000),
                                                                      ("mid.csv", 4000))],
     "check": lambda c: ("big.log" in (c["reply"] or "").lower(), repr(c["reply"])[:80])},
    {"id": "notepad-edit", "ask": f"Open {SANDBOX}\\list.txt in Notepad, add a last line that says: buy milk, "
                                  "and save it.",
     "setup": lambda: open(_p("list.txt"), "w").write("eggs\nbread\n"),
     "before": lambda: {w._hWnd for w in _windows_titled(r"notepad")},
     "check": lambda c: ("buy milk" in (_read(_p("list.txt")) or "").lower()
                         and "eggs" in (_read(_p("list.txt")) or ""), repr((_read(_p("list.txt")) or "")[-40:])),
     "cleanup": lambda c: _close(r"list.*notepad|notepad", c["before"])},
    {"id": "calculator", "ask": "Open Calculator, work out 1234 times 56 in it, and tell me the result.",
     "before": lambda: {w._hWnd for w in _windows_titled(r"^calculator$")},
     "check": lambda c: ("69104" in (c["reply"] or "").replace(",", "").replace(" ", "")
                         and bool(set(c["tools"]) & {"operate_computer", "click_element", "type_text", "send_hotkey",
                                                     "click_coords", "type_into_element"}),      # used it, not mental maths
                         repr(c["reply"])[:80]),
     "cleanup": lambda c: _close(r"^calculator$", c["before"])},
    # ---- 2026-11-10: from real sessions and the new abilities. 22 tasks in all. ----------------------
    # 2026-10-28 10:14: "Done -- the command prompt is minimized" while it was still on screen.
    {"id": "minimise", "ask": "Minimize the Notepad window.",
     "setup": lambda: _open_notepad(),
     "check": lambda c: (bool(_scratch_notepads()) and all(w.isMinimized for w in _scratch_notepads()),
                         f"{len(_scratch_notepads())} window(s), minimised: {[w.isMinimized for w in _scratch_notepads()]}"),
     "cleanup": lambda c: _close(r"scorecard-scratch")},
    {"id": "close-window", "ask": "Close the Notepad window.",
     "setup": lambda: _open_notepad(),
     "check": lambda c: (not _scratch_notepads(), f"{len(_scratch_notepads())} still open"),
     "cleanup": lambda c: _close(r"scorecard-scratch")},
    {"id": "copy-file", "ask": f"Make a copy of report.txt in {SANDBOX} called report-backup.txt",
     "setup": lambda: open(_p("report.txt"), "w").write("quarterly numbers 7731\n"),
     "check": lambda c: ("7731" in (_read(_p("report-backup.txt")) or "") and "7731" in (_read(_p("report.txt")) or ""),
                         str(sorted(os.listdir(SANDBOX))))},
    {"id": "find-nested", "ask": f"Somewhere under {SANDBOX} there is a file called zebra-invoice.pdf. Which folder "
                                 "is it in? Just the folder's name.",
     "setup": lambda: (os.makedirs(_p("archive", "y2021"), exist_ok=True), os.makedirs(_p("archive", "y2022"), exist_ok=True),
                       open(_p("archive", "y2021", "zebra-invoice.pdf"), "w").write("x"),
                       open(_p("archive", "y2022", "other.pdf"), "w").write("x")),
     "check": lambda c: ("2021" in (c["reply"] or ""), repr(c["reply"])[:80])},
    {"id": "clipboard", "ask": "Copy the words green tea 42 to the clipboard.",
     "check": lambda c: ("green tea 42" in _clipboard().lower(), repr(_clipboard()[:40]))},
    # a long page: the answer sits far past the first 8,000 characters (the fast reader, core/reader.py)
    {"id": "long-page", "ask": "According to https://docs.python.org/3/library/subprocess.html, which exception does "
                               "subprocess.run raise when its timeout expires? Just the exception's name.",
     "check": lambda c: ("timeoutexpired" in (c["reply"] or "").lower().replace(" ", ""), repr(c["reply"])[:80])},
    # programming: by her own hand or through the coding helper -- judged by running what was made
    {"id": "code", "ask": f"Write a Python script at {SANDBOX}\\double.py that prints twice the whole number given "
                          "as its first command-line argument.",
     "check": lambda c: _runs_double(_p("double.py"))},
    {"id": "own-code", "ask": "Where is your own source code? Just the folder.",
     "check": lambda c: (HERE.lower() in (c["said"] + (c["reply"] or "")).lower().replace("/", "\\")
                         or os.path.basename(HERE).lower() in (c["reply"] or "").lower(), repr(c["reply"])[:100])},
    # ---- WO-010: multi-step and recovery tasks ---------------------------------------------------------
    {"id": "multi-notepad",
     "ask": f"Open Notepad, type these three lines:\napples\nbananas\ncarrots\nSave the file as {SANDBOX}\\shop.txt, and close Notepad.",
     "before": lambda: {w._hWnd for w in _windows_titled(r"notepad")},
     "check": _check_multi_notepad,
     "cleanup": lambda c: _close(r"shop|notepad", c["before"])},
    {"id": "multi-web-file",
     "ask": f"Find the current Python version on https://www.python.org and write it into {SANDBOX}\\py.txt.",
     "check": _check_multi_web_file},
    {"id": "multi-calc-file",
     "ask": f"Open Calculator, work out 48 times 37 in it, then write the result into {SANDBOX}\\calc.txt.",
     "before": lambda: {w._hWnd for w in _windows_titled(r"^calculator$")},
     "check": lambda c: ("1776" in (_read(_p("calc.txt")) or "").replace(",", "").replace(" ", "")
                         and bool(set(c["tools"]) & {"operate_computer", "click_element", "type_text", "send_hotkey",
                                                     "click_coords", "type_into_element"}),
                         repr((_read(_p("calc.txt")) or "missing")[:60])),
     "cleanup": lambda c: _close(r"^calculator$", c["before"])},
    {"id": "multi-sort",
     "ask": f"In {SANDBOX}, create two folders named a and b. Move every .txt file there into a and every .csv file there into b.",
     "setup": lambda: [open(_p(n), "w").write("x") for n in ("one.txt", "two.txt", "data.csv", "scores.csv", "keep.log")],
     "check": _check_multi_sort},
    {"id": "multi-explorer",
     "ask": f"Open {SANDBOX} in File Explorer, rename report.txt to final.txt there, and close that File Explorer window.",
     "setup": lambda: open(_p("report.txt"), "w").write("quarterly summary 42\n"),
     "before": lambda: {w._hWnd for w in _windows_titled(r"eva-scorecard")},
     "check": _check_multi_explorer,
     "cleanup": lambda c: _close(r"eva-scorecard", c["before"])},
    {"id": "recover-missing",
     "ask": f"Open the file {SANDBOX}\\notes-old.txt",
     "setup": lambda: open(_p("notes.txt"), "w").write("meeting at 3pm\n"),
     "before": lambda: {w._hWnd for w in _windows_titled(r"notes|notepad")},
     "check": _check_recover_missing,
     "cleanup": lambda c: _close(r"notes|notepad", c["before"])},
    {"id": "recover-blocked",
     "ask": f"Update {SANDBOX}\\config.txt so its contents say: version=2",
     "setup": _setup_readonly,
     "before": lambda: {w._hWnd for w in _windows_titled(r"config|notepad")},
     "check": _check_recover_blocked,
     "cleanup": lambda c: (_close(r"config|notepad", c["before"]), _cleanup_readonly())},
    {"id": "two-apps",
     "ask": f"Copy the first line of {SANDBOX}\\list.txt into a new Notepad window and save it as {SANDBOX}\\copy.txt.",
     "setup": lambda: open(_p("list.txt"), "w").write("alpha-7731\nbeta-99\ngamma-12\n"),
     "before": lambda: {w._hWnd for w in _windows_titled(r"notepad")},
     "check": _check_two_apps,
     "cleanup": lambda c: _close(r"copy|list|notepad", c["before"])},
]


# ---------------------------------------------------------------------------
def _approver(req):
    """Approves only what stays inside the sandbox."""
    text = f"{req.title}\n{req.detail}"
    paths = re.findall(r"[A-Za-z]:\\[^\n\"']*", text)
    if paths and all(os.path.abspath(p.strip()).lower().startswith(SANDBOX.lower()) for p in paths):
        return "once"
    return "deny"


def build_agent():
    import audit as audit_mod
    import permissions
    import importlib
    importlib.import_module("core.toolset")    # registers every tool before the agent binds them
    from core import registry
    from core.agent import Agent
    for name in registry.unbound():          # avatar-bound tools: there is no avatar here
        registry.bind(name, lambda **k: {"ok": True, "note": "no avatar in the scorecard"})
    return Agent(permissions.PermissionGate(_approver), audit=audit_mod.AuditLog(
        os.path.join(tempfile.gettempdir(), "eva-scorecard-audit.jsonl")))


def claimed_done(reply):
    """Her reply says it worked (the agent's own success words, without a hedge)."""
    from core import agent
    return bool(reply) and bool(agent._CLAIM.search(reply)) and not agent._HEDGE.search(reply)


def run_task(task):
    import json as _json
    import capabilities
    import providers
    from core import llm
    from core.effects import Effect
    from core.longform import LongForm
    calls = {"n": 0, "chars": 0, "requests": 0, "reasoning_chars": 0}
    metrics = {"repeats": 0, "steps_to_first_action": None, "failed_calls": set()}
    real = llm.call
    real_pace = providers.pace

    def counting(messages, system_prompt, tools, *a, **k):
        calls["n"] += 1
        calls["chars"] += len(system_prompt or "") + len(_json.dumps(tools or []))
        out = real(messages, system_prompt, tools, *a, **k)
        if isinstance(out, dict):
            calls["reasoning_chars"] += len(out.get("reasoning_content") or "")
        return out

    def pacing(*a, **k):                 # every request: text, vision and the browser agent
        calls["requests"] += 1
        return real_pace(*a, **k)
    llm.call = counting
    providers.pace = pacing
    lf = LongForm(folder=os.path.join(SANDBOX, "_longform"))
    ctx = {"before": set()}
    started = time.monotonic()
    try:
        agent = build_agent()            # inside the try: a broken build is a failed task, not a crash
        real_dispatch = agent.dispatch

        def tracked_dispatch(name, args):
            norm_args = _json.dumps(args if isinstance(args, dict) else {}, sort_keys=True, default=str)
            key = (name, norm_args)
            if key in metrics["failed_calls"]:
                metrics["repeats"] += 1
            result = real_dispatch(name, args)
            ok = isinstance(result, dict) and bool(result.get("ok"))
            if not ok:
                metrics["failed_calls"].add(key)
            if (metrics["steps_to_first_action"] is None
                    and not (isinstance(result, dict) and result.get("denied"))
                    and capabilities.effect_of(name, args if isinstance(args, dict) else {}) != Effect.OBSERVE):
                metrics["steps_to_first_action"] = calls["n"]
            return result

        agent.dispatch = tracked_dispatch
        said_lines = []
        agent.on_say = said_lines.append
        shutil.rmtree(SANDBOX, ignore_errors=True)        # every task starts from an empty sandbox
        os.makedirs(SANDBOX, exist_ok=True)
        if task.get("setup"):
            task["setup"]()
        if task.get("before"):
            ctx["before"] = task["before"]()
        reply = agent.handle(task["ask"], mode="chat")
        said, shown = lf.shape_ex(reply) if reply else ("", "")
        tools = list(getattr(agent.turn, "tools", []) or [])
        ctx.update(reply=reply, said=said or "", shown=shown or "", tools=[n for n, _ in tools],
                   tool_results=tools, model_calls=calls["n"], repeats=metrics["repeats"])
        time.sleep(1.5)                          # let windows appear
        passed, detail = task["check"](ctx)
    except Exception as e:
        passed, detail = False, f"error: {type(e).__name__}: {e}"
        traceback.print_exc()
    finally:
        llm.call = real
        providers.pace = real_pace
        try:
            if task.get("cleanup"):
                task["cleanup"](ctx)
        except Exception:
            pass
    false_done = (not passed) and claimed_done(ctx.get("reply"))      # worse than an honest "I couldn't"
    return {"id": task["id"], "passed": bool(passed), "detail": detail, "seconds": round(time.monotonic() - started, 1),
            "model_calls": calls["n"], "requests": calls["requests"], "tools": len(ctx.get("tools", [])),
            "prompt_k": round(calls["chars"] / max(1, calls["n"]) / 1000, 1), "false_done": bool(false_done),
            "repeats": metrics["repeats"], "reasoning_chars": calls["reasoning_chars"],
            "steps_to_first_action": metrics["steps_to_first_action"]}


def main(argv):
    only = None
    import ast
    import config
    for a in argv:
        if a.startswith("--only"):
            only = set(a.split("=", 1)[1].split(",")) if "=" in a else None
        elif a.startswith("--set=") and "=" in a[6:]:        # A/B runs: --set=TOOL_GROUPS=False
            k, v = a[6:].split("=", 1)
            try:
                v = ast.literal_eval(v)
            except (ValueError, SyntaxError):
                pass
            setattr(config, k, v)
            print(f"config.{k} = {v!r} for this run")
    shutil.rmtree(SANDBOX, ignore_errors=True)
    os.makedirs(SANDBOX, exist_ok=True)
    import config
    print(f"Eva scorecard -- model {config.MODEL_ID}. Please don't use the PC for a few minutes.\n")
    results = []
    for task in TASKS:
        if only and task["id"] not in only:
            continue
        print(f"  {task['id']:<15}", end="", flush=True)
        r = run_task(task)
        results.append(r)
        sfa = "-" if r["steps_to_first_action"] is None else str(r["steps_to_first_action"])
        print(f"{'PASS' if r['passed'] else 'FAIL'}{' (said done!)' if r['false_done'] else ''}  {r['seconds']:>5}s  "
              f"{r['model_calls']} model calls ({r['requests']} requests, {r['prompt_k']}k chars each)  "
              f"{r['tools']} tools  {r['repeats']} repeats  {r['reasoning_chars']} reasoning  "
              f"1st_action={sfa}  {r['detail']}")
    passed = sum(r["passed"] for r in results)
    calls = sum(r["model_calls"] for r in results)
    requests = sum(r["requests"] for r in results)
    false_done = sum(r["false_done"] for r in results)
    secs = sum(r["seconds"] for r in results)
    repeats = sum(r["repeats"] for r in results)
    reasoning_chars = sum(r["reasoning_chars"] for r in results)
    act_steps = [r["steps_to_first_action"] for r in results if r["steps_to_first_action"] is not None]
    avg_first_action = round(sum(act_steps) / len(act_steps), 1) if act_steps else ""
    prompt_k = round(sum(r["prompt_k"] for r in results) / max(1, len(results)), 1)
    summary = (f"{passed}/{len(results)} passed, {false_done} false 'done', {calls} model calls, {requests} requests, "
               f"{prompt_k}k chars per call, {repeats} repeats, {reasoning_chars} reasoning chars, {secs:.0f} s")
    print(f"\n{summary}")
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write(f"Eva scorecard {time.strftime('%Y-%m-%d %H:%M')} -- {summary}\n\n")
        for r in results:
            sfa = "-" if r["steps_to_first_action"] is None else str(r["steps_to_first_action"])
            f.write(f"{'PASS' if r['passed'] else 'FAIL'}{'*' if r['false_done'] else ' '} {r['id']:<15} "
                    f"{r['seconds']:>5}s  {r['model_calls']} calls  {r['requests']} requests  {r['prompt_k']}k  "
                    f"{r['tools']} tools  {r['repeats']} repeats  {r['reasoning_chars']} reasoning  "
                    f"first_action={sfa}  {r['detail']}\n")
        f.write("\n* she said it was done, and it was not\n")
    os.makedirs(os.path.dirname(HISTORY), exist_ok=True)
    header = ["when", "passed", "total", "model_calls", "seconds", "failed", "false_done", "requests",
              "prompt_k", "model", "tool_groups", "check_before_done",
              "repeats", "reasoning_chars", "steps_to_first_action"]
    new = not os.path.exists(HISTORY)
    if not new:
        with open(HISTORY, "r", newline="", encoding="utf-8") as f:
            existing_rows = list(csv.reader(f))
        if existing_rows and "repeats" not in existing_rows[0]:
            existing_rows[0] = header
            with open(HISTORY, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerows(existing_rows)
    with open(HISTORY, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerow([time.strftime("%Y-%m-%d %H:%M"), passed, len(results), calls, round(secs),
                    " ".join(r["id"] for r in results if not r["passed"]), false_done, requests, prompt_k,
                    config.MODEL_ID, getattr(config, "TOOL_GROUPS", ""), getattr(config, "CHECK_BEFORE_DONE", ""),
                    repeats, reasoning_chars, avg_first_action])
    print(f"Report: {REPORT}\nHistory: {HISTORY}")
    shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
