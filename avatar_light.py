"""Eva -- a lighter copy of her character file, for a quick start.

2026-12-22: web/assets/character.glb is 28 MB with four 4096 x 4096 textures, for a character about 115 x 218
pixels on screen. Reading, unpacking and sending those to the graphics card was most of the time before she could
be seen. This makes the same file with its pictures scaled down, once, in the background, into ~/.eva/cache; the
next start draws that one. Mesh, bones, expressions, physics and materials are copied byte for byte.

    path = ready()          the light copy that belongs to the present character.glb, or "" (use the original)
    make()                  builds it if it is missing; False when there is nothing to gain or it could not be done

shrink() is pure (bytes in, bytes out) and never touches the original file.
"""
import io
import json
import os
import struct

from logger import get_logger

log = get_logger(__name__)

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "web", "assets", "character.glb")
MAX_SIDE = 1024                 # at twice her normal size her face still has more pixels than the screen shows
THUMB_SIDE = 64                 # the preview picture inside a VRM file: never shown
VERSION = 1                     # raise it when shrink() changes, so old copies are made again


def cache_dir():
    return os.path.join(os.path.expanduser("~"), ".eva", "cache")


def key(source=None):
    """Which character this is: size and time of the file. "" when there is none."""
    try:
        st = os.stat(source or SOURCE)
    except OSError:
        return ""
    return f"{VERSION}-{MAX_SIDE}-{st.st_size}-{int(st.st_mtime)}"


def light_path(source=None):
    k = key(source)
    return os.path.join(cache_dir(), f"character-{k}.glb") if k else ""


def ready(source=None):
    p = light_path(source)
    try:
        return p if p and os.path.getsize(p) > 1000 else ""
    except OSError:
        return ""


def _read(data):
    """(json, binary) of a GLB file."""
    magic, version, total = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total > len(data):
        raise ValueError("not a glTF 2 binary file")
    n, kind = struct.unpack_from("<I4s", data, 12)
    if kind != b"JSON":
        raise ValueError("no JSON chunk")
    doc, at = json.loads(data[20:20 + n]), 20 + n
    n, kind = struct.unpack_from("<I4s", data, at)
    if kind != b"BIN\0":
        raise ValueError("no binary chunk")
    return doc, memoryview(data)[at + 8:at + 8 + n]


def _thumbnail(doc):
    """The image that is only the file's preview picture, or None."""
    ext, textures = doc.get("extensions") or {}, doc.get("textures") or []
    image = ((ext.get("VRMC_vrm") or {}).get("meta") or {}).get("thumbnailImage")
    tex = ((ext.get("VRM") or {}).get("meta") or {}).get("texture")
    if image is None and isinstance(tex, int) and 0 <= tex < len(textures):
        image = textures[tex].get("source")
    if image is None:
        return None
    used = set()

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("index"), int):
                used.add(x["index"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(doc.get("materials"))
    for m in (ext.get("VRM") or {}).get("materialProperties") or []:
        used.update(v for v in (m.get("textureProperties") or {}).values() if isinstance(v, int))
    if any(0 <= t < len(textures) and textures[t].get("source") == image for t in used):
        return None                                       # also painted on her: not only a preview
    return image


def _smaller(raw, side):
    """The same picture with its longer side at most `side`, or None when it is small already."""
    from PIL import Image
    im = Image.open(io.BytesIO(raw))
    w, h = im.size
    if max(w, h) <= side or im.format not in ("PNG", "JPEG"):
        return None
    k = side / max(w, h)
    size = (max(1, round(w * k)), max(1, round(h * k)))
    if im.mode == "P":
        im = im.convert("RGBA" if "transparency" in im.info else "RGB")
    # Channel by channel: Pillow would otherwise weight the colours by the alpha, and materials that ignore alpha
    # (skin, normal maps) would turn black where it is 0.
    im = Image.merge(im.mode, [c.resize(size, Image.LANCZOS) for c in im.split()])
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92) if raw[:2] == b"\xff\xd8" else im.save(out, "PNG", compress_level=4)
    return out.getvalue() if out.tell() < len(raw) else None


def shrink(data, max_side=MAX_SIDE):
    """The same character with smaller pictures. None: nothing to gain (or not one plain file)."""
    doc, blob = _read(data)
    views = doc.get("bufferViews") or []
    if len(doc.get("buffers") or []) != 1 or doc["buffers"][0].get("uri"):
        return None
    thumb, new = _thumbnail(doc), {}
    for i, im in enumerate(doc.get("images") or []):
        v = im.get("bufferView")
        if v is None or v in new:
            continue
        a = views[v].get("byteOffset", 0)
        small = _smaller(bytes(blob[a:a + views[v]["byteLength"]]), THUMB_SIDE if i == thumb else max_side)
        if small:
            new[v] = small
    if not new:
        return None
    parts, at = [], 0
    for i, v in enumerate(views):
        a = v.get("byteOffset", 0)
        piece = new.get(i) or bytes(blob[a:a + v["byteLength"]])
        v["byteOffset"], v["byteLength"] = at, len(piece)
        pad = -len(piece) % 4
        parts.append(piece + b"\0" * pad)
        at += len(piece) + pad
    doc["buffers"][0]["byteLength"] = at
    head = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    head += b" " * (-len(head) % 4)
    return b"".join([struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(head) + 8 + at),
                     struct.pack("<I4s", len(head), b"JSON"), head, struct.pack("<I4s", at, b"BIN\0"), *parts])


def make(source=None):
    """Builds the light copy if the present character has none. For a background thread."""
    src, dst = source or SOURCE, light_path(source)
    if not dst or ready(source):
        return False
    tmp = dst + ".part"
    try:
        with open(src, "rb") as f:
            data = f.read()
        small = shrink(data)
        if not small:
            return False
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(tmp, "wb") as f:
            f.write(small)
        os.replace(tmp, dst)
    except Exception as e:
        log.warning(f"No light copy of the character ({type(e).__name__}: {e}) -- the original is used.")
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False
    for name in os.listdir(os.path.dirname(dst)):          # copies of an earlier character
        if name.startswith("character-") and name.endswith(".glb") and name != os.path.basename(dst):
            try:
                os.remove(os.path.join(os.path.dirname(dst), name))
            except OSError:
                pass
    log.info(f"Light copy of the character made for the next start: {len(data) / 1e6:.1f} -> {len(small) / 1e6:.1f} MB.")
    return True
