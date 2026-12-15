"""The scenario runner tidies up after itself (2026-12-15: "why does the test not clean up after itself?").

Before each scenario it notes what is there: the top-level windows, and the entries of the folders a job could
save into. After the scenario -- passed, failed or stopped -- it removes only what appeared in between:

- Eva's automation browser is closed through its own close function (it relaunches on the next browser_open).
- A window that appeared belongs to a process that either STARTED during the scenario (it is ended, so no
  "save changes?" prompt is left behind) or was already running (the window alone is closed with WM_CLOSE; a
  process that was running before is never ended -- it may be the person's own Notepad).
- A file or folder that appeared in a watched folder during the scenario goes to the Recycle Bin, so a mistake
  can be undone. Nothing that was there before is touched.

Then it checks the screen is back: any window still there that was not there before is reported.
Windows only; every step is best effort and reported, never raised."""
import os
import time

WATCHED = [os.path.join(os.path.expanduser("~"), p) for p in
           ("Documents", "Desktop", "Downloads", os.path.join("OneDrive", "Documents"), os.path.join("OneDrive", "Desktop"))]


def _windows():
    """{handle: (pid, title)} of the visible, titled top-level windows, Eva's own left out."""
    import ctypes
    import desktop_control as dc
    out = {}
    user32 = ctypes.windll.user32
    for w in dc.list_windows().get("windows") or []:
        h = int(w["handle"])
        if user32.IsWindowVisible(h):
            out[h] = (dc._window_pid(h), w.get("title") or "")
    return out


def _entries(folders):
    seen = {}
    for f in folders:
        try:
            seen[f] = set(os.listdir(f))
        except OSError:
            seen[f] = None
    return seen


def to_recycle_bin(path):
    """Deleted the way Explorer deletes: into the Recycle Bin."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
    FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(path) + "\0", None,
                         FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not os.path.exists(path)


class Tidy:
    def __init__(self, folders=None, close_browser=None):
        self.folders = list(folders or WATCHED)
        self.close_browser = close_browser
        self.t0, self.before_windows, self.before_files = 0.0, {}, {}

    def begin(self):
        self.t0 = time.time()
        self.before_windows = _windows()
        self.before_files = _entries(self.folders)

    def end(self):
        """Removes what the scenario left. Returns words for the report: what was removed, what is left."""
        import psutil
        import desktop_control as dc
        done, left = [], []
        if self.close_browser:
            try:
                self.close_browser()
                done.append("closed the test browser")
            except Exception as e:
                left.append(f"the test browser did not close ({e})")
        time.sleep(0.5)
        new = {h: v for h, v in _windows().items() if h not in self.before_windows}
        ended = set()
        for h, (pid, title) in new.items():
            started_now = False
            try:
                started_now = pid and psutil.Process(pid).create_time() >= self.t0 - 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            if started_now and pid not in ended:
                try:
                    p = psutil.Process(pid)
                    p.terminate()
                    p.wait(3)
                except psutil.TimeoutExpired:
                    psutil.Process(pid).kill()
                except psutil.NoSuchProcess:
                    pass
                except Exception as e:
                    left.append(f"could not end {title!r} ({e})")
                    continue
                ended.add(pid)
                done.append(f"closed {title!r}")
            elif not started_now:
                r = dc.close_window(h)
                (done if r.get("ok") else left).append(f"{'closed' if r.get('ok') else 'could not close'} {title!r}")
        for folder, had in self.before_files.items():
            if had is None:
                continue
            try:
                now = set(os.listdir(folder))
            except OSError:
                continue
            for name in sorted(now - had):
                path = os.path.join(folder, name)
                try:
                    if os.path.getctime(path) < self.t0 - 1:
                        continue                 # older than the scenario: synced in, not made by it
                except OSError:
                    continue
                if to_recycle_bin(path):
                    done.append(f"moved {path} to the Recycle Bin")
                else:
                    left.append(f"could not remove {path}")
        time.sleep(1.0)
        still = [t for h, (p, t) in _windows().items() if h not in self.before_windows]
        left += [f"still open: {t!r}" for t in still]
        return done, left
