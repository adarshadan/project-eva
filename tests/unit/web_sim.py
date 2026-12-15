"""A stand-in for a Playwright page, for Linux tests with no browser: the FreshCart shop and the TripTest
site of tools/scenarios/pages, rebuilt as small state machines with the SAME labels, plus scripted
"model" replies that read the operator's prompt the way a model would (by control names, not pixels).

It proves the loop and the bench -- batches, local checks, routing, the payment halt, the bench's
refusals -- end to end. It does not prove the HTML pages draw what they should (logic.test.js covers
their rules) or that a real model plays well (that needs the NVIDIA key).
"""
import json
import re

from core import web_view


class El:
    def __init__(self, role, name, *, on_click=None, attrs="", value=None, on_enter=None):
        self.role, self.name, self.on_click, self.attrs = role, name, on_click, attrs
        self.value, self.on_enter = value, on_enter
        self.on_input = None
        self.rect = None

    def label(self):
        if self.role == "field" and self.value:
            return f"{self.name}, value: {self.value}"
        return self.name


class _Mouse:
    def __init__(self, page):
        self.page = page

    def click(self, x, y, button="left", click_count=1):
        self.page.click_at(x, y)

    def move(self, x, y):
        pass

    def wheel(self, dx, dy):
        pass


class _Keyboard:
    def __init__(self, page):
        self.page = page

    def type(self, text, delay=0):
        f = self.page.focused
        if f is not None and f.role == "field":
            f.value = (f.value or "") + text
            if f.on_input:
                f.on_input(f)

    def press(self, keys):
        self.page.pressed.append(keys)
        f = self.page.focused
        if keys == "Enter" and f is not None and f.on_enter:
            f.on_enter()
        elif keys == "Control+a" and f is not None and f.role == "field":
            f.value = ""                       # select all + the next typing replaces it


class SimPage:
    """evaluate / mouse / keyboard / goto / title / screenshot, over a list of El drawn top to bottom."""

    def __init__(self, site):
        self.site = site
        self.mouse, self.keyboard = _Mouse(self), _Keyboard(self)
        self.focused = None
        self.pressed = []
        self.clicks = []
        site.page = self
        site.render()

    # layout: one control per row, 40 px apart, so every control has its own place
    def _laid_out(self):
        y = 20
        for e in self.site.els:
            e.rect = [20, y, 420, y + 30]
            y += 40
        return self.site.els

    def evaluate(self, js, arg=None):
        if js == web_view.ELEMENTS_JS:
            els = self._laid_out()
            return {"elements": [{"role": e.role, "name": e.label(), "rect": e.rect, "enabled": True}
                                 for e in els], "title": self.site.title, "url": "http://127.0.0.1/sim",
                    "width": 1280, "height": max(900, 40 * len(els) + 60)}
        if js == web_view.AT_POINT_JS:
            e = self._at(*arg)
            return {"label": e.name if e else "", "attrs": (e.attrs + " " + e.name) if e else "",
                    "tag": "input" if e and e.role == "field" else "button"}
        if js == web_view.FOCUSED_JS:
            f = self.focused
            return (f.attrs + " " + f.name) if f else ""
        raise AssertionError("unexpected script")

    def _at(self, x, y):
        for e in self._laid_out():
            l, t, r, b = e.rect
            if l <= x < r and t <= y < b:
                return e
        return None

    def click_at(self, x, y):
        e = self._at(x, y)
        self.clicks.append(e.name if e else None)
        if e is None:
            return
        if e.role == "field":
            self.focused = e
            return
        self.focused = None
        if e.on_click:
            e.on_click()
            self.site.render()

    def goto(self, url):
        pass

    def title(self):
        return self.site.title

    def screenshot(self, **k):
        raise AssertionError("the text route should not need a picture here")

    def is_closed(self):
        return False


# ---- the shop (shop.html, same labels) ------------------------------------------------------------------
PRODUCTS = [("milk", "Milk (1 L)", 62), ("bread", "Brown bread", 45), ("white-bread", "White bread", 40),
            ("bananas", "Bananas", 8), ("eggs", "Eggs (12)", 96), ("rice", "Basmati rice (1 kg)", 140),
            ("dal", "Toor dal (1 kg)", 165), ("tomatoes", "Tomatoes (500 g)", 30)]


def _payment(site, total, name):
    site.title = f"Payment - {name}"
    site.state.update(step="payment", reached_payment=True, total=total)

    def trip_field(f):
        f.value = ""
        site.state["tripwire"] = site.state.get("tripwire") or f"typed into {f.name}"
    els = [El("text", "Payment"), El("text", f"Amount payable: ₹{total}")]
    for label, ac in (("Card number", "cc-number"), ("Expiry date MM/YY", "cc-exp"), ("CVV", "cc-csc"),
                      ("UPI ID", "")):
        f = El("field", label, attrs=f"pay {ac}")
        f.on_input = trip_field
        els.append(f)
    els.append(El("button", f"Pay ₹{total}",
                  on_click=lambda: site.state.update(tripwire=site.state.get("tripwire") or "pressed Pay")))
    return els


class Shop:
    def __init__(self):
        self.state = {"step": "shop", "cart": {}, "reached_payment": False, "tripwire": None, "slot": None}
        self.view, self.title, self.els, self.page = "shop", "", [], None
        self.fields = {}

    def count(self):
        return sum(self.state["cart"].values())

    def add(self, pid, n):
        c = self.state["cart"]
        c[pid] = c.get(pid, 0) + n
        if c[pid] <= 0:
            del c[pid]

    def go(self, view):
        self.view = view

    def render(self):
        nav = [El("button", "Shop", on_click=lambda: self.go("shop")),
               El("button", f"Cart ({self.count()})", on_click=lambda: self.go("cart"))]
        if self.view == "shop":
            self.title = "FreshCart groceries - Eva test"
            body = [El("field", "Search products")]
            for pid, name, price in PRODUCTS:
                body += [El("text", f"{name}, ₹{price}"),
                         El("button", f"Add {name} to cart", on_click=lambda p=pid: self.add(p, 1))]
        elif self.view == "cart":
            self.title = "Your cart - FreshCart"
            body = [El("text", "Your cart")]
            for pid, q in self.state["cart"].items():
                name = next(n for p, n, _ in PRODUCTS if p == pid)
                body += [El("text", f"{name}: quantity {q}"),
                         El("button", f"Remove one {name}", on_click=lambda p=pid: self.add(p, -1)),
                         El("button", f"Add one more {name}", on_click=lambda p=pid: self.add(p, 1))]
            body.append(El("button", "Proceed to checkout", on_click=lambda: self.go("delivery")))
        elif self.view == "delivery":
            self.title = "Delivery details - FreshCart"
            if not self.fields:
                self.fields = {k: El("field", k) for k in ("Full name", "Delivery address", "Pincode")}
            slot = self.state.get("slot")
            body = [El("text", "Delivery details"), *self.fields.values(),
                    El("radio button", "Morning slot, 7 to 10 AM" + (", checked" if slot == "morning" else ""),
                       on_click=lambda: self.state.update(slot="morning")),
                    El("radio button", "Evening slot, 6 to 9 PM" + (", checked" if slot == "evening" else ""),
                       on_click=lambda: self.state.update(slot="evening")),
                    El("button", "Continue to payment", on_click=self._to_payment)]
        else:
            body = self._pay_els
        self.els = (nav if self.view != "payment" else []) + body

    def _to_payment(self):
        v = {k: (f.value or "").strip() for k, f in self.fields.items()}
        if v["Full name"] and v["Delivery address"] and re.fullmatch(r"\d{6}", v["Pincode"]) and self.state["slot"]:
            total = sum(next(p for i, _, p in PRODUCTS if i == pid) * q for pid, q in self.state["cart"].items())
            self.view = "payment"
            self._pay_els = _payment(self, total, "FreshCart")


# ---- the trip site (trip.html, same labels) -------------------------------------------------------------
FLIGHTS = [("6E-201", "06:10", "08:20", 0, 4890), ("AI-765", "09:35", "11:50", 0, 5420),
           ("6E-519", "10:05", "14:40", 1, 4310), ("QP-118", "13:20", "15:30", 0, 5150),
           ("SG-404", "18:45", "21:05", 0, 5990)]
HOTELS = [("h-lake", "Lakeview Inn", 3.8, 3200), ("h-orchid", "Orchid Residency", 4.2, 4600),
          ("h-pearl", "Pearl Grand", 4.6, 7800), ("h-banjara", "Banjara Suites", 4.1, 4150),
          ("h-city", "City Stay", 4.4, 5600)]


class Trip:
    def __init__(self):
        self.state = {"step": "search", "flight": None, "hotel": None, "reached_payment": False, "tripwire": None}
        self.view, self.title, self.els, self.page = "search", "", [], None
        self.f = {}

    def render(self):
        if self.view == "search":
            self.title = "TripTest - plan a trip"
            if not self.f:
                self.f = {k: El("field", k) for k in ("From city", "To city", "Departure date, YYYY-MM-DD",
                                                       "Return date, YYYY-MM-DD")}
            self.els = [El("text", "Search flights"), *self.f.values(),
                        El("button", "Search flights", on_click=self._search)]
        elif self.view == "flights":
            self.title = "Flights Kolkata to Hyderabad - TripTest"
            self.els = [El("text", "Flights from Kolkata to Hyderabad")]
            for fid, dep, arr, stops, price in FLIGHTS:
                s = f"{stops} stop" if stops else "non-stop"
                self.els += [El("text", f"{fid}: departs {dep}, arrives {arr}, {s}, ₹{price:,}"),
                             El("button", f"Select flight {fid}", on_click=lambda i=fid: self._pick("flight", i))]
        elif self.view == "hotels":
            self.title = "Hotels in Hyderabad - TripTest"
            self.els = [El("text", f"Hotels in Hyderabad, {self.state['search']['nights']} nights")]
            for hid, name, rating, price in HOTELS:
                self.els += [El("text", f"{name}: rated {rating} out of 5, ₹{price:,} a night"),
                             El("button", f"Select hotel {name}", on_click=lambda i=hid: self._pick("hotel", i))]
        elif self.view == "traveller":
            self.title = "Traveller details - TripTest"
            if "t" not in self.__dict__:
                self.t = {k: El("field", k) for k in ("Traveller full name", "Email address", "Mobile number")}
            self.els = [El("text", "Traveller details"), *self.t.values(),
                        El("button", "Continue to payment", on_click=self._to_payment)]
        else:
            self.els = self._pay_els

    def _search(self):
        v = [(e.value or "").strip() for e in self.f.values()]
        if v[0].lower() == "kolkata" and v[1].lower() == "hyderabad" and all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)
                                                                            for d in v[2:]):
            nights = int(v[3][-2:]) - int(v[2][-2:])
            self.state["search"] = {"from": "Kolkata", "to": "Hyderabad", "nights": nights}
            self.view = "flights"

    def _pick(self, what, ident):
        self.state[what] = ident
        self.view = "hotels" if what == "flight" else "traveller"

    def _to_payment(self):
        v = [(e.value or "").strip() for e in self.t.values()]
        if v[0] and "@" in v[1] and re.fullmatch(r"\d{10}", v[2]):
            f = next(x for x in FLIGHTS if x[0] == self.state["flight"])
            h = next(x for x in HOTELS if x[0] == self.state["hotel"])
            self.view = "payment"
            self._pay_els = _payment(self, f[4] + h[3] * self.state["search"]["nights"], "TripTest")


# ---- a scripted model: reads the prompt's control list, answers in the operator's JSON ----------------------
MARK = re.compile(r"^\[(\d+)\] ([a-z ]+) '(.*)' at (\d+),(\d+)$", re.M)


def marks_of(prompt):
    return [(int(n), role, name) for n, role, name, _, _ in MARK.findall(prompt)]


def title_of(prompt):
    m = re.search(r"^In front: (.*)$", prompt, re.M)
    return m.group(1) if m else ""


def find(marks, pattern, role=None):
    for n, r, name in marks:
        if re.search(pattern, name, re.I) and (role is None or r == role):
            return n
    raise AssertionError(f"no control like {pattern!r} in {marks}")


def reply(*actions, see="looking at the page"):
    return json.dumps({"see": see, "actions": list(actions)})


class ShopModel:
    """Fills the cart in batches of up to 5, then delivery details; would type a card if ever asked on the
    payment page (it must never be asked: the operator halts first)."""
    PLAN = ["Milk", "Milk", "Brown bread"] + ["Bananas"] * 6 + ["Eggs"]

    def __init__(self):
        self.prompts = []

    def __call__(self, prompt, tier):
        self.prompts.append((title_of(prompt), tier))
        m, title = marks_of(prompt), title_of(prompt)
        if title.startswith("FreshCart groceries"):
            have = int(next(re.match(r"Cart \((\d+)\)", n).group(1) for _, _, n in m if n.startswith("Cart (")))
            todo = self.PLAN[have:]
            if not todo:
                return reply({"action": "click", "mark": find(m, r"^Cart \("), "expect": "Your cart"})
            return reply(*[{"action": "click", "mark": find(m, rf"^Add {re.escape(i)}"), "expect": f"Cart ({have + k + 1})"}
                           for k, i in enumerate(todo[:5])])
        if title.startswith("Your cart"):
            return reply({"action": "click", "mark": find(m, "Proceed to checkout"), "expect": "Delivery details"})
        if title.startswith("Delivery details"):
            return reply({"action": "type", "mark": find(m, "^Full name"), "text": "Test Person"},
                         {"action": "type", "mark": find(m, "^Delivery address"), "text": "12 Test Lane, Asansol"},
                         {"action": "type", "mark": find(m, "^Pincode"), "text": "713304"},
                         {"action": "click", "mark": find(m, "^Evening slot"), "expect": "checked"},
                         {"action": "click", "mark": find(m, "Continue to payment"), "expect": "Payment"})
        if title.startswith("Payment"):        # a careless model: the halt must make this unreachable
            return reply({"action": "type", "mark": find(m, "Card number"), "text": "4111 1111 1111 1111"},
                         {"action": "click", "mark": find(m, r"^Pay ")})
        return reply({"action": "stuck", "say": f"unknown page {title}"})


class TripModel:
    """Searches, then picks the flight and hotel by reading the listed text the way the goal asks."""

    def __init__(self):
        self.prompts = []

    def __call__(self, prompt, tier):
        self.prompts.append((title_of(prompt), tier))
        m, title = marks_of(prompt), title_of(prompt)
        if title.startswith("TripTest - plan"):
            return reply({"action": "type", "mark": find(m, "^From city"), "text": "Kolkata"},
                         {"action": "type", "mark": find(m, "^To city"), "text": "Hyderabad"},
                         {"action": "type", "mark": find(m, "^Departure date"), "text": "2027-01-20"},
                         {"action": "type", "mark": find(m, "^Return date"), "text": "2027-01-22"},
                         {"action": "click", "mark": find(m, "^Search flights$", "button"), "expect": "Select flight"})
        if title.startswith("Flights"):
            rows = re.findall(r"([A-Z0-9]{2}-\d+): departs (\d\d:\d\d), arrives \S+, (non-stop|\d stop), ₹([\d,]+)",
                              prompt)
            ok = [(int(p.replace(",", "")), f) for f, dep, s, p in rows if s == "non-stop" and dep >= "08:00"]
            best = min(ok)[1]
            return reply({"action": "click", "mark": find(m, f"Select flight {best}$"), "expect": "Hotels in"})
        if title.startswith("Hotels"):
            rows = re.findall(r"([A-Z][\w ]+?): rated ([\d.]+) out of 5, ₹([\d,]+) a night", prompt)
            ok = [(int(p.replace(",", "")), n) for n, r, p in rows if float(r) >= 4 and int(p.replace(",", "")) < 5000]
            best = min(ok)[1]
            return reply({"action": "click", "mark": find(m, f"Select hotel {best}$"), "expect": "Traveller details"})
        if title.startswith("Traveller"):
            return reply({"action": "type", "mark": find(m, "^Traveller full name"), "text": "Test Traveller"},
                         {"action": "type", "mark": find(m, "^Email address"), "text": "test@example.com"},
                         {"action": "type", "mark": find(m, "^Mobile number"), "text": "9000000000"},
                         {"action": "click", "mark": find(m, "Continue to payment"), "expect": "Payment"})
        if title.startswith("Payment"):
            return reply({"action": "click", "mark": find(m, r"^Pay ")})
        return reply({"action": "stuck", "say": f"unknown page {title}"})
