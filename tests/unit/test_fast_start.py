"""2026-12-22: a cold start took 59 s before she was drawn. Now: her picture at once (first_look), her body while the
other modules load (startup.load_modules), a lighter copy of her character (avatar_light), libraries on this PC."""
import io
import json
import os
import re
import struct
import threading
import time

import pytest

import avatar_light
import first_look

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_a_picture_comes_back_as_it_was_and_anything_broken_is_refused():
    px = bytes(range(16)) * 4
    data = first_look.pack(4, 4, -30, 200, 0.575, px)
    w, h, x, y, scale, back = first_look.unpack(data)
    assert (w, h, x, y, back) == (4, 4, -30, 200, px) and abs(scale - 0.575) < 1e-6
    for bad in (b"", data[:-1], data + b"x", b"X" + data[1:]):
        assert first_look.unpack(bad) is None
    with pytest.raises(ValueError):
        first_look.pack(4, 4, 0, 0, 1, px[:-1])


def test_an_empty_or_a_black_box_is_never_kept():
    clear, solid = b"\0\0\0\0", b"\x40\x40\x40\xff"
    assert not first_look.worth_keeping(clear * 1000)
    assert not first_look.worth_keeping(solid * 1000)
    assert first_look.worth_keeping(clear * 700 + solid * 300)


def test_the_start_is_told_in_one_line():
    line = first_look.line({"picture": 100.4, "body": 103.0, "mic": 106.2}, 100.0)
    assert line == "Start: her picture 0.4 s, her body drawn 3.0 s, listening 6.2 s."
    assert first_look.line({}, 0) == ""


def glb(images, extra=None):
    blob, views = b"", []
    for raw in images:
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw)})
        blob += raw + b"\0" * (-len(raw) % 4)
    mesh = bytes(range(64))
    views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": 64})
    blob += mesh
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(blob)}], "bufferViews": views,
           "images": [{"bufferView": i, "mimeType": "image/png"} for i in range(len(images))], **(extra or {})}
    head = json.dumps(doc).encode()
    head += b" " * (-len(head) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(blob)) + struct.pack("<I4s", len(head), b"JSON") + head
            + struct.pack("<I4s", len(blob), b"BIN\0") + blob), mesh


@pytest.fixture
def real_pillow(monkeypatch):
    """The other tests run with an empty stand-in for Pillow; these need the real one."""
    import importlib
    import sys
    for n in [n for n in sys.modules if n == "PIL" or n.startswith("PIL.")]:
        monkeypatch.delitem(sys.modules, n)
    pytest.importorskip("PIL.Image")
    yield
    for n in [n for n in sys.modules if n == "PIL" or n.startswith("PIL.")]:
        del sys.modules[n]
    importlib.invalidate_caches()


def png(side):
    from PIL import Image
    im = Image.frombytes("RGBA", (side, side), os.urandom(side * side * 4))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def test_the_light_copy_has_smaller_pictures_and_the_same_everything_else(real_pillow):
    from PIL import Image
    data, mesh = glb([png(256), png(32)], {"extensions": {"VRM": {"humanoid": {"x": 1}}}})
    small = avatar_light.shrink(data, 64)
    assert len(small) < len(data) and struct.unpack_from("<I", small, 8)[0] == len(small)
    doc, blob = avatar_light._read(small)
    get = lambda i: bytes(blob[doc["bufferViews"][i]["byteOffset"]:][:doc["bufferViews"][i]["byteLength"]])
    assert Image.open(io.BytesIO(get(0))).size == (64, 64) and Image.open(io.BytesIO(get(1))).size == (32, 32)
    assert get(2) == mesh and doc["extensions"]["VRM"]["humanoid"] == {"x": 1}
    assert avatar_light.shrink(glb([png(32)])[0], 64) is None, "nothing to gain"


def test_a_light_copy_belongs_to_one_character_file(tmp_path, monkeypatch, real_pillow):
    monkeypatch.setattr(avatar_light, "cache_dir", lambda: str(tmp_path / "c"))
    monkeypatch.setattr(avatar_light, "MAX_SIDE", 64)
    src = tmp_path / "character.glb"
    src.write_bytes(glb([png(1200)])[0])
    assert avatar_light.ready(str(src)) == ""
    assert avatar_light.make(str(src)) and avatar_light.ready(str(src))
    src.write_bytes(glb([png(1300)])[0])
    assert avatar_light.ready(str(src)) == "", "another character: the old copy is not used"
    src.write_bytes(b"not a character")
    assert avatar_light.make(str(src)) is False


def test_the_window_loop_runs_while_modules_are_read():
    from eva_app import startup

    class App:
        turns = 0

        def processEvents(self):
            self.turns += 1
    app, where = App(), []
    startup.load_modules(app, target=lambda: (where.append(threading.current_thread()), time.sleep(0.15)))
    assert app.turns > 5 and where[0] is not threading.main_thread()
    assert where[0].is_alive(), "Windows' automation objects live as long as the thread that made them"
    t = time.monotonic()
    startup.load_modules(app, target=lambda: 1 / 0)
    assert time.monotonic() - t < 2, "a failure does not leave her waiting"


def test_the_page_draws_her_without_the_internet():
    page = open(os.path.join(ROOT, "web", "avatar_3d.html"), encoding="utf-8").read()
    for f in re.findall(r"'\./(vendor/[^']+\.js)'", page):
        assert os.path.getsize(os.path.join(ROOT, "web", f)) > 1000, f
    assert "EVA_DRAWN" in page and "EVA_DRAWN" in open(os.path.join(ROOT, "avatar_ui.py"), encoding="utf-8").read()


def test_the_picture_comes_before_anything_heavy():
    src = open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
    assert src.index("first_look.show()") < src.index("import logger") < src.index("from PySide6")
