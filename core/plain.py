"""Eva core -- what the person may see. Codes, exceptions, paths into the program and server messages belong in eva.log;
a person gets the plain sentence. 2026-12-22: "sometimes some random error pops up ... that's not something user should
be able to see". Used where text leaves her: the bubble, her voice, the task card. Generic: no list of known errors."""
import re

from logger import get_logger

log = get_logger(__name__)

_TECH = re.compile(
    r"""\[?(?:WinError|Errno)\s*-?\d+\]?             # [WinError 2]
      | \b(?:Error|error|status)\ code:?\s*\d{3}       # Error code: 410
      | \b[A-Z]\w*(?:Error|Exception|Timeout)\b        # ValueError
      | \bTraceback\b | \bHTTP/?\d | \b0x[0-9a-fA-F]{4,}
      | \{\s*['"]\w+['"]\s*:                           # {'type': ...
      | \bname\ '\w+'\ is\ not\ defined | \bobject\ has\ no\ attribute\b | \bpositional\ argument
      | \b[a-z]+(?:_[a-z0-9]+)+\s*(?:\(|=|:|failed|raised|->)   # some_tool(, some_tool failed
      | \b(?:hwnd|errno|stderr|exit\ code|handle)\s*[=:]?\s*\d+
    """, re.X)
_LEAD = re.compile(r"[\s,;:(\[-]+$")


def plain(text, instead="Something didn't work there.") -> str:
    """`text` without its technical part. A text with none comes back untouched."""
    text = str(text or "")
    m = _TECH.search(text)
    if not m:
        return text
    head = text[:m.start()]
    cut = max(head.rfind(": "), head.rfind(" ("), head.rfind(" -- "), head.rfind(". "))
    kept = _LEAD.sub("", head[:cut + 1] if cut > 0 else ("" if len(head.split()) < 4 else head)).strip()
    log.info(f"Kept from the person's eyes: {text[:300]!r}")
    if len(kept.split()) < 3:
        return instead
    return kept if kept.endswith((".", "!", "?")) else kept + "."
