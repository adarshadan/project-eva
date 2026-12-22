"""Eva -- she is there at once: a picture of herself, shown before anything heavy is loaded.

2026-12-22 on the PC: a cold start took 59 s before she was drawn (Windows reading and scanning a few hundred
modules, then the web engine, then the character). None of that is needed to SHOW her. At the end of every start
the page hands over one frame of her standing; it is kept in ~/.eva/first_look.bin with where it was on the screen.
The next start puts that picture there as its very first act -- plain Windows calls, no Qt, no imaging library --
and takes it away when her real body has drawn its first frame in the same place.

    show()                       first line of main.py; False when there is no picture (then a start looks as before)
    gone()                       her body is drawn: the picture goes
    save(w, h, x, y, scale, px)  px: w*h pixels, 4 bytes each, blue green red alpha, colours multiplied by alpha
    mark("mic") / report()       the start's milestones, for one line in eva.log

The picture lives in a window of its own on a thread of its own, which clicks pass through. If showing it ever went
wrong hard enough to end the program, the next start leaves it out (the .trying file).
"""
import os
import struct
import sys
import threading
import time

MAGIC = b"EVAPIC1\0"
HEAD = "<8sIIiif"                                  # magic, width, height, x, y, her size (config.AVATAR_SCALE)
MAX_SIDE = 2000
MAX_SECONDS = 180                                  # never longer than this, whatever happens to her body

_began = time.time()
_marks, _said = {}, [False]
_state = {"hwnd": None, "thread": None, "scale": None, "close": threading.Event()}


# ---- the kept picture -------------------------------------------------------------------------------------
def path():
    return os.path.join(os.path.expanduser("~"), ".eva", "first_look.bin")


def pack(w, h, x, y, scale, pixels):
    if not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE) or len(pixels) != w * h * 4:
        raise ValueError(f"not a {w} x {h} picture: {len(pixels)} bytes")
    return struct.pack(HEAD, MAGIC, w, h, x, y, scale) + bytes(pixels)


def unpack(data):
    """(w, h, x, y, scale, pixels), or None for anything that is not one whole picture."""
    n = struct.calcsize(HEAD)
    if len(data) < n:
        return None
    magic, w, h, x, y, scale = struct.unpack_from(HEAD, data)
    if magic != MAGIC or not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE) or len(data) != n + w * h * 4:
        return None
    return w, h, x, y, scale, data[n:]


def worth_keeping(pixels):
    """A frame with her in it: something drawn, and a clear surround (never a black or an empty box)."""
    alpha = pixels[3::4]
    if not alpha:
        return False
    drawn = sum(1 for a in alpha[::7] if a > 200) / max(1, len(alpha[::7]))
    clear = sum(1 for a in alpha[::7] if a == 0) / max(1, len(alpha[::7]))
    return 0.05 < drawn < 0.8 and clear > 0.2


def save(w, h, x, y, scale, pixels):
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".part", "wb") as f:
        f.write(pack(w, h, x, y, scale, pixels))
    os.replace(p + ".part", p)


# ---- showing it -------------------------------------------------------------------------------------------
def same_dpi_as_ever():
    """Windows' scaling mode for the program, set before its first window: the one pyautogui sets when it is
    imported (system-aware), which used to happen first."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def show():
    if sys.platform != "win32" or _state["thread"]:
        return False
    trying = path() + ".trying"
    try:
        if os.path.exists(trying):
            os.remove(trying)                      # it ended the program last time: this start does without
            os.remove(path())
            return False
        with open(path(), "rb") as f:
            pic = unpack(f.read(MAX_SIDE * MAX_SIDE * 4 + 64))
        if not pic:
            return False
        with open(trying, "w"):
            pass
    except OSError:
        return False
    same_dpi_as_ever()
    up = threading.Event()
    _state["scale"] = pic[4]
    _state["thread"] = threading.Thread(target=_window, args=(pic, up, trying), name="eva-first-look", daemon=True)
    _state["thread"].start()
    up.wait(1.0)
    return _state["hwnd"] is not None


def check(scale):
    """The settings are read by now: a picture of another size than she will have goes at once."""
    if _state["scale"] is not None and abs(_state["scale"] - float(scale)) > 0.001:
        gone(0)


def gone(after=0.12):
    """Her body is drawn (a moment later, so that its frame has reached the screen first)."""
    if after:
        t = threading.Timer(after, _state["close"].set)
        t.daemon = True
        t.start()
    else:
        _state["close"].set()


def _window(pic, up, trying):
    try:
        _run_window(pic, up)
    except Exception as e:
        _state["error"] = f"{type(e).__name__}: {e}"
    finally:
        _state["hwnd"] = None
        up.set()
        try:
            os.remove(trying)
        except OSError:
            pass


def _run_window(pic, up):
    import ctypes
    from ctypes import wintypes as w
    width, height, x, y, _, pixels = pic
    u, g = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32", use_last_error=True)

    class Blend(ctypes.Structure):
        _fields_ = [("op", ctypes.c_byte), ("flags", ctypes.c_byte), ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_byte)]

    class Info(ctypes.Structure):                  # BITMAPINFOHEADER and one unused colour
        _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG), ("planes", w.WORD), ("bits", w.WORD),
                    ("compression", w.DWORD), ("image", w.DWORD), ("xppm", w.LONG), ("yppm", w.LONG),
                    ("used", w.DWORD), ("important", w.DWORD), ("colour", w.DWORD)]

    def sig(fn, res, *args):
        fn.restype, fn.argtypes = res, args
        return fn
    H, P = ctypes.c_void_p, ctypes.POINTER
    create = sig(u.CreateWindowExW, H, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                 ctypes.c_int, ctypes.c_int, H, H, H, H)
    update = sig(u.UpdateLayeredWindow, w.BOOL, H, H, P(w.POINT), P(w.SIZE), H, P(w.POINT), w.DWORD, P(Blend), w.DWORD)
    show_window = sig(u.ShowWindow, w.BOOL, H, ctypes.c_int)
    destroy = sig(u.DestroyWindow, w.BOOL, H)
    peek = sig(u.PeekMessageW, w.BOOL, P(w.MSG), H, w.UINT, w.UINT, w.UINT)
    dispatch = sig(u.DispatchMessageW, ctypes.c_ssize_t, P(w.MSG))
    get_dc, release_dc = sig(u.GetDC, H, H), sig(u.ReleaseDC, ctypes.c_int, H, H)
    new_dc, delete_dc = sig(g.CreateCompatibleDC, H, H), sig(g.DeleteDC, w.BOOL, H)
    section = sig(g.CreateDIBSection, H, H, P(Info), w.UINT, P(ctypes.c_void_p), H, w.DWORD)
    select, delete = sig(g.SelectObject, H, H, H), sig(g.DeleteObject, w.BOOL, H)

    # layered | clicks pass through | not in the taskbar | never takes the focus | on top;  a plain popup of the
    # ready-made class "Static", so no window procedure of ours is ever called by Windows
    hwnd = create(0x80000 | 0x20 | 0x80 | 0x8000000 | 0x8, "Static", "Eva", 0x80000000, x, y, width, height,
                  None, None, None, None)
    if not hwnd:
        raise ctypes.WinError(ctypes.get_last_error())
    screen = get_dc(None)
    mem = new_dc(screen)
    info, bits = Info(40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0, 0), ctypes.c_void_p()
    bitmap = section(screen, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
    try:
        if not bitmap or not bits.value:
            raise OSError("no bitmap")
        ctypes.memmove(bits, pixels, width * height * 4)
        old = select(mem, bitmap)
        ok = update(hwnd, screen, ctypes.byref(w.POINT(x, y)), ctypes.byref(w.SIZE(width, height)), mem,
                    ctypes.byref(w.POINT(0, 0)), 0, ctypes.byref(Blend(0, 0, 255, 1)), 2)
        select(mem, old)
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        show_window(hwnd, 4)                       # without activating
        _state["hwnd"] = hwnd
        mark("picture")
        up.set()
        msg, until = w.MSG(), time.monotonic() + MAX_SECONDS
        while not _state["close"].wait(0.03) and time.monotonic() < until:
            while peek(ctypes.byref(msg), None, 0, 0, 1):
                dispatch(ctypes.byref(msg))
    finally:
        destroy(hwnd)
        if bitmap:
            delete(bitmap)
        delete_dc(mem)
        release_dc(None, screen)


# ---- how long the start took ------------------------------------------------------------------------------
def mark(name):
    _marks.setdefault(name, time.time())


def began():
    """When the program itself began (Python's own start included), if Windows tells."""
    try:
        import psutil
        t = psutil.Process().create_time()
        return t if 0 <= _began - t < 600 else _began
    except Exception:
        return _began


NAMES = (("picture", "her picture"), ("body", "her body drawn"), ("gestures", "all her gestures"),
         ("features", "ready to work"), ("mic", "listening"))


def line(marks, start):
    said = [f"{label} {marks[n] - start:.1f} s" for n, label in NAMES if n in marks]
    return "Start: " + ", ".join(said) + "." if said else ""


def report(force=False):
    """The one line, once everything has happened (or force: whatever has). None until then / after that."""
    if _said[0] or not (force or all(n in _marks for n in ("body", "gestures", "features", "mic"))):
        return None
    _said[0] = True
    return line(dict(_marks), began())
