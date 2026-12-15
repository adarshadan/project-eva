"""Eva's operator on a web page instead of a Windows window (2026-12-15, Adi: "We can test in Linux browser right?").

A Playwright page is turned into exactly what the operator gets on Windows: numbered controls and the
text row by row (from the page's accessibility roles and names, the way UI Automation reads a browser),
or a screenshot with the same numbers drawn on it for the vision route. Its tool calls (click_coords,
type_text, send_hotkey, scroll, browser_open) become mouse and keyboard on the page. So the planner,
the router, the batches and the local checks run unchanged; only the eyes and hands are swapped.

It is a TEST bench, and it is guarded on its own, whatever the model says:
  - it only opens addresses on the hosts it was given (the local scenario server);
  - it refuses to type anything that looks like a card number, or into a card/CVV/expiry/UPI field;
  - it refuses to press a control whose label is about paying (Pay, Buy now, Place order, Book now),
    except "checkout" steps, which move to a delivery page and charge nothing;
  - it has no apps, no files, no sign-in.
What it does NOT prove: that Windows UI Automation reads a real browser or app the same way. That is
what tools/run_scenarios.py --driver desktop is for, on the PC.
"""
import base64
import hashlib
import io
import re
from urllib.parse import urlparse

import finance_guard
from core import operator as op

# Roles as Eva's UI Automation reader names them (structure.py), from the page's tags and ARIA roles.
ELEMENTS_JS = r"""
() => {
  const out = [];
  const vw = innerWidth, vh = innerHeight;
  const ROLE = {button: "button", link: "link", textbox: "field", searchbox: "field", combobox: "combo box",
    listbox: "combo box", checkbox: "check box", radio: "radio button", menuitem: "menu item", tab: "tab item",
    option: "list item", listitem: "list item", gridcell: "text", img: "image", slider: "slider",
    heading: "text", status: "text"};
  function role(e) {
    const r = (e.getAttribute("role") || "").toLowerCase();
    if (ROLE[r]) return ROLE[r];
    const t = e.tagName.toLowerCase();
    if (t === "button") return "button";
    if (t === "a" && e.href) return "link";
    if (t === "select") return "combo box";
    if (t === "textarea") return "field";
    if (t === "input") {
      const ty = (e.type || "text").toLowerCase();
      if (ty === "checkbox") return "check box";
      if (ty === "radio") return "radio button";
      if (ty === "button" || ty === "submit") return "button";
      if (ty === "hidden") return null;
      return "field";
    }
    return null;
  }
  function name(e) {
    let n = e.getAttribute("aria-label") || "";
    if (!n && e.labels && e.labels.length) n = e.labels[0].innerText;
    if (!n) n = e.getAttribute("placeholder") || e.getAttribute("title") || e.getAttribute("alt") || "";
    if (!n && e.tagName.toLowerCase() !== "input") n = e.innerText || "";
    n = n.replace(/\s+/g, " ").trim();
    const t = e.tagName.toLowerCase();
    if ((t === "input" || t === "textarea") && !/^(checkbox|radio|button|submit)$/i.test(e.type || "") && e.value)
      n += ", value: " + e.value;
    if (t === "select" && e.selectedOptions && e.selectedOptions[0]) n += ", selected: " + e.selectedOptions[0].text;
    if ((e.type === "checkbox" || e.type === "radio") && e.checked) n += ", checked";
    return n;
  }
  function shown(e) {
    const s = getComputedStyle(e);
    return s.visibility !== "hidden" && s.display !== "none";
  }
  const seenText = new Set();
  for (const e of document.querySelectorAll("*")) {
    if (!shown(e)) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.right < 0 || r.top > vh || r.left > vw) continue;
    let ro = role(e);
    if (!ro) {
      // plain words: leaf blocks of text, so the page reads row by row like a window does
      const t = e.tagName.toLowerCase();
      if (!/^(p|span|h1|h2|h3|h4|li|label|td|th|div)$/.test(t)) continue;
      if ([...e.children].some(c => (c.innerText || "").trim())) continue;
      const txt = (e.innerText || "").replace(/\s+/g, " ").trim();
      if (!txt || seenText.has(txt + r.top)) continue;
      seenText.add(txt + r.top);
      out.push({role: "text", name: txt, rect: [r.left, r.top, r.right, r.bottom].map(Math.round), enabled: true});
      continue;
    }
    out.push({role: ro, name: name(e), rect: [r.left, r.top, r.right, r.bottom].map(Math.round),
              enabled: !e.disabled});
  }
  return {elements: out, title: document.title, url: location.href, width: vw, height: vh};
}
"""

AT_POINT_JS = r"""
([x, y]) => {
  let e = document.elementFromPoint(x, y);
  while (e && !/^(button|a|input|select|textarea)$/i.test(e.tagName) && !e.getAttribute("role")) e = e.parentElement;
  if (!e) return {label: "", attrs: ""};
  const label = (e.getAttribute("aria-label") || e.innerText || e.value || "").replace(/\s+/g, " ").trim();
  const attrs = ["id", "name", "autocomplete", "placeholder", "aria-label"].map(a => e.getAttribute(a) || "").join(" ");
  return {label, attrs, tag: e.tagName.toLowerCase()};
}
"""

FOCUSED_JS = r"""
() => { const e = document.activeElement; if (!e) return "";
  return ["id", "name", "autocomplete", "placeholder", "aria-label"].map(a => e.getAttribute(a) || "").join(" "); }
"""

# "checkout" moves a cart to a delivery-address page; it charges nothing. Everything else money-shaped is refused.
_ALLOWED_MONEYISH = re.compile(r"^(proceed to |go to )?check\s*out$", re.I)

_KEY = {"enter": "Enter", "return": "Enter", "tab": "Tab", "esc": "Escape", "escape": "Escape",
        "backspace": "Backspace", "delete": "Delete", "space": "Space", "up": "ArrowUp", "down": "ArrowDown",
        "left": "ArrowLeft", "right": "ArrowRight", "home": "Home", "end": "End", "pageup": "PageUp",
        "pagedown": "PageDown", "ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift",
        "win": "Meta", "cmd": "Meta"}


def playwright_keys(keys):
    """Eva's hotkey text ("ctrl+a", "enter", "Down") -> Playwright's ("Control+a", "Enter", "ArrowDown")."""
    parts = [p.strip() for p in re.split(r"\s*\+\s*", str(keys or "").strip()) if p.strip()]
    out = []
    for p in parts:
        low = p.lower()
        if low in _KEY:
            out.append(_KEY[low])
        elif re.fullmatch(r"f\d{1,2}", low):
            out.append(low.upper())
        elif len(p) == 1:
            out.append(p.lower() if len(parts) > 1 else p)
        else:
            out.append(p[:1].upper() + p[1:])
    return "+".join(out)


def money_click_reason(label, payment_page=False):
    """Why this bench refuses to press a control with this label, or None."""
    text = " ".join(str(label or "").split())
    if _ALLOWED_MONEYISH.match(text):
        return None
    return finance_guard.button_reason(text, payment_page)


class WebView:
    """observe_text / observe / dispatch over one Playwright page (sync API)."""

    def __init__(self, page, allowed_hosts=("127.0.0.1", "localhost")):
        self.page = page
        self.allowed_hosts = tuple(allowed_hosts)
        self.refused = []          # every step the bench refused: (tool, why)
        self.done = []             # every step it did: (tool, short args)

    # ---- eyes ----------------------------------------------------------------------------------------
    def snapshot(self):
        return self.page.evaluate(ELEMENTS_JS)

    def observe_text(self):
        snap = self.snapshot()
        els = snap.get("elements") or []
        size = (int(snap.get("width") or 1280), int(snap.get("height") or 800))
        marks = op.marks_from_elements(els, screen=size, limit=op.MAX_MARKS_TEXT)
        texts = op.text_rows(els)
        title = snap.get("title") or ""
        fp = hashlib.sha1(repr((title, [(m["role"], m["name"], tuple(m["rect"])) for m in marks], texts))
                          .encode("utf-8", "ignore")).hexdigest()[:16]
        return {"marks": marks, "texts": texts, "title": title, "url": snap.get("url") or "", "window": 1,
                "rect": (0, 0, size[0], size[1]), "fp": fp, "text_only": True}

    def observe(self, crop=None):
        """The vision route's look: a screenshot with the numbers drawn on, as on Windows."""
        from PIL import Image
        obs = self.observe_text()
        kw = {}
        origin = (0, 0)
        if crop:
            l, t, r, b = (max(0, int(v)) for v in crop)
            kw["clip"] = {"x": l, "y": t, "width": max(1, r - l), "height": max(1, b - t)}
            origin = (l, t)
        png = self.page.screenshot(**kw)
        img = Image.open(io.BytesIO(png)).convert("RGB")
        all_marks = obs["marks"]
        marks = [dict(m) for m in all_marks[:op.MAX_MARKS]]
        if crop:
            marks = [m for m in all_marks if crop[0] <= m["x"] < crop[2] and crop[1] <= m["y"] < crop[3]]
            marks = marks[:op.MAX_MARKS]
        shown, grid = img, None
        import config
        if getattr(config, "OPERATOR_GRID", True):
            from core import locate
            grid = locate.make_grid(img.width, img.height, origin=origin)
            shown = locate.draw_grid(img, grid)
        marked = op.draw_marks(shown, marks, origin=origin)
        buf = io.BytesIO()
        marked.save(buf, format="PNG")
        obs.update(b64=base64.b64encode(buf.getvalue()).decode("ascii"), dims=marked.size, scale=1.0,
                   origin=origin, marks=marks, all_marks=all_marks, grid=grid.as_dict() if grid else None,
                   image=img, image_origin=origin)
        obs.pop("text_only", None)
        return obs

    def capture(self):
        """A plain screenshot of the page and its top-left, for finding words or pictures (core/locate.py)."""
        from PIL import Image
        return Image.open(io.BytesIO(self.page.screenshot())).convert("RGB"), (0, 0)

    # ---- hands ---------------------------------------------------------------------------------------
    def _refuse(self, tool, why):
        self.refused.append((tool, why))
        return {"ok": False, "denied": True, "error": f"the test bench refused this: {why}"}

    def _on_payment_page(self):
        try:
            return bool(op.payment_page(self.observe_text()))
        except Exception:
            return True                         # unsure: treat it as one (stricter)

    def dispatch(self, tool, args):
        args = dict(args or {})
        try:
            return self._dispatch(tool, args)
        except Exception as e:                  # a page error is a failed step, never a crash of the run
            return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}

    def _dispatch(self, tool, args):
        page = self.page
        if tool in ("click_coords", "double_click_coords", "right_click_coords"):
            x, y = int(args["x"]), int(args["y"])
            hit = page.evaluate(AT_POINT_JS, [x, y]) or {}
            why = money_click_reason(hit.get("label"), self._on_payment_page())
            if why:
                return self._refuse(tool, why)
            if finance_guard.payment_field_reason(hit.get("attrs") or ""):
                # focusing a card field is the step before typing into it: refused too
                return self._refuse(tool, "it is a payment field")
            button = "right" if tool.startswith("right") else "left"
            page.mouse.click(x, y, button=button, click_count=2 if tool.startswith("double") else 1)
            self.done.append((tool, f"{x},{y} {hit.get('label', '')[:40]}"))
            return {"ok": True}
        if tool == "type_text":
            text = str(args.get("text") or "")
            if finance_guard.looks_like_card_number(text):
                return self._refuse(tool, "the text looks like a card number")
            focused = page.evaluate(FOCUSED_JS) or ""
            why = finance_guard.payment_field_reason(focused)
            if why:
                return self._refuse(tool, f"the box in focus is a payment field ({why})")
            page.keyboard.type(text, delay=5)
            self.done.append((tool, text[:40]))
            return {"ok": True}
        if tool == "send_hotkey":
            keys = playwright_keys(args.get("keys"))
            if not keys:
                return {"ok": False, "error": "no keys"}
            if keys == "Enter" and self._on_payment_page():
                return self._refuse(tool, "Enter on a payment page can submit it")
            page.keyboard.press(keys)
            self.done.append((tool, keys))
            return {"ok": True}
        if tool == "scroll":
            if "x" in args and "y" in args:
                page.mouse.move(int(args["x"]), int(args["y"]))
            page.mouse.wheel(0, -int(args.get("amount") or -5) * 100)
            return {"ok": True}
        if tool == "browser_open":
            url = str(args.get("url") or "")
            host = (urlparse(url).hostname or "").lower()
            if host not in self.allowed_hosts:
                return self._refuse(tool, f"{host or url!r} is not one of the test pages")
            page.goto(url)
            self.done.append((tool, url))
            return {"ok": True, "title": page.title()}
        if tool == "list_windows":
            return {"windows": [{"handle": 1, "title": page.title()}]}
        if tool == "focus_window":
            return {"ok": True}
        if tool == "launch_app":
            return self._refuse(tool, "there are no apps in the browser test")
        return {"ok": False, "error": f"{tool} is not available in the browser test"}
