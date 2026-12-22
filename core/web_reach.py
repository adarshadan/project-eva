"""Eva core -- reading the internet without driving a browser (after Agent-Reach).

Three channels, each with an ordered fallback, each refusing private and
internal addresses:
  read_web_page   a page as clean text: Jina Reader (r.jina.ai) first -- it
                  renders JavaScript pages and returns readable Markdown --
                  then a direct fetch with the HTML stripped. Challenge pages
                  ("Just a moment...") are recognised and reported, not
                  returned as content. Privacy: Jina Reader sees the URL; set
                  WEB_READER = "direct" in config.py to keep requests local.
  video_transcript     a video's captions as text, from the tracks its page publishes (any site).
  read_feed       the newest items of an RSS/Atom feed (feedparser).
Everything returned is third-party text, so it taints the turn like a page.
The browser tools remain for pages that need clicking, a login, or a human.
"""
import html
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urlparse

import config
from logger import get_logger

log = get_logger(__name__)

MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 24000
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
_CHALLENGE = ("just a moment...", "performing security verification", "attention required! | cloudflare",
              "verify you are human", "requiring captcha", "enable javascript and cookies to continue")


def public_url(url: str):
    """(normalised url, None) or (None, reason). Only public http(s) hosts."""
    url = str(url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url if url and "://" not in url else url
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return None, "only http(s) web addresses can be read"
    if p.username or p.password:
        return None, "addresses with a name or password in them are not read"
    host = p.hostname.lower()
    if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal", ".lan")):
        return None, "addresses on this computer or the local network are not read this way"
    try:
        for *_, addr in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(addr[0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return None, f"{host} is a private or internal address"
    except Exception as e:
        return None, f"could not find {host}: {e}"
    return url, None


def is_challenge(text: str) -> bool:
    head = (text or "")[:4000].casefold()
    return any(marker in head for marker in _CHALLENGE) and len(text) < 20000


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "iframe", "template"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.title, self._skip, self._in_title = [], "", 0, False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(raw: str):
    p = _Text()
    try:
        p.feed(raw)
    except Exception:
        pass
    text = html.unescape("".join(p.parts))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return " ".join(p.title.split()), text


def _get(url, headers=None, timeout=30):
    import requests
    with requests.get(url, headers={"User-Agent": UA, **(headers or {})}, timeout=timeout, stream=True,
                      allow_redirects=True) as r:
        r.raise_for_status()
        body = r.raw.read(MAX_BYTES + 1, decode_content=True)
        if len(body) > MAX_BYTES:
            raise ValueError("the page is larger than 5 MB")
        final = r.url
        ctype = r.headers.get("content-type", "")
        enc = r.encoding or "utf-8"
    # A redirect may land somewhere private; check where it ended up.
    if final != url:
        ok, why = public_url(final)
        if not ok:
            raise ValueError(f"the page redirected to a disallowed address ({why})")
    return body.decode(enc, errors="replace"), ctype, final


def _trim(text):
    return (text[:MAX_TEXT], len(text) > MAX_TEXT)


def read_web_page(url: str):
    target, why = public_url(url)
    if not target:
        return {"ok": False, "error": why}
    attempts = []
    if getattr(config, "WEB_READER", "jina") == "jina":
        try:
            text, _ctype, _ = _get(f"https://r.jina.ai/{target}", {"Accept": "text/plain", "X-Return-Format": "markdown"})
            if is_challenge(text):
                attempts.append("reader: the site showed a human-verification page")
            elif len(text.strip()) > 200:
                m = re.search(r"^Title:\s*(.+)$", text, re.M)
                body, cut = _trim(text)
                return {"ok": True, "url": target, "title": (m.group(1).strip() if m else ""), "text": body,
                        "via": "reader", **({"truncated": True} if cut else {})}
            else:
                attempts.append("reader: almost no text came back")
        except Exception as e:
            attempts.append(f"reader: {type(e).__name__}: {str(e)[:120]}")
    try:
        raw, ctype, final = _get(target)
        if "html" in ctype or raw.lstrip()[:1] == "<":
            title, text = html_to_text(raw)
        else:
            title, text = "", raw
        if is_challenge(text) or is_challenge(raw[:6000]):
            attempts.append("direct: the site showed a human-verification page")
        elif len(text.strip()) > 80:
            body, cut = _trim(text)
            return {"ok": True, "url": final, "title": title, "text": body, "via": "direct",
                    **({"truncated": True} if cut else {})}
        else:
            attempts.append("direct: the page has almost no text without JavaScript")
    except Exception as e:
        attempts.append(f"direct: {type(e).__name__}: {str(e)[:120]}")
    log.info(f"read_web_page could not read {target}: {attempts}")
    return {"ok": False, "url": target, "error": "could not read the page this way: " + "; ".join(attempts),
            "hint": "open it with browser_open and read it with browser_extract instead"}


def _search_elsewhere(q):
    """DuckDuckGo answers some connections with a "prove you are human" page, which was reported as "0 results" and
    searched again five times (2026-12-22 14:15). A connected search service answers instead; nothing is got around."""
    from core import registry
    tool = registry.get("exa__web_search_exa")
    if tool is not None:
        r = tool.fn(query=q)
        if r.get("ok"):
            return {**r, "query": q, "via": "Exa"}
    return {"ok": False, "query": q, "error": "the search page asks to prove a human is there, so it gives no results; "
            "searching again will not help. Read a page you know with read_web_page, or open a search in the browser."}


def web_search(query: str, limit: int = 5):
    """Search the public web using DuckDuckGo HTML and return top search results (title, url, snippet)."""
    import urllib.parse
    import requests
    q = str(query or "").strip()
    if not q:
        return {"ok": False, "error": "query cannot be empty"}
    limit = max(1, min(int(limit or 5), 10))
    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(q)}"
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
        r.raise_for_status()
        if "result__a" not in r.text and re.search(r"anomaly|challenge", r.text):
            return _search_elsewhere(q)
        titles = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', r.text, re.S)
        snippets = re.findall(r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>', r.text, re.S)
        results = []
        for (href, raw_title), raw_snip in zip(titles, snippets):
            title = html.unescape(re.sub(r'<[^>]+>', '', raw_title)).strip()
            snip = html.unescape(re.sub(r'<[^>]+>', '', raw_snip)).strip()
            actual_url = href
            if "uddg=" in href:
                p = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                actual_url = p.get("uddg", [href])[0]
            elif href.startswith("//"):
                actual_url = "https:" + href
            if not title:
                continue
            results.append({"title": title, "url": actual_url, "snippet": snip})
            if len(results) >= limit:
                break
        return {"ok": True, "query": q, "results": results, "count": len(results)}
    except Exception as e:
        log.warning(f"web_search failed for {q!r}: {e}")
        return {"ok": False, "error": f"search failed: {type(e).__name__}: {e}"}


# ---- YouTube --------------------------------------------------------------------------
# ---- a video's captions, from any site ----------------------------------------------------------------
# 2026-12-15: no site is built in. A video page that has captions publishes them as tracks -- an HTML
# <track> (WebVTT), a .vtt/.srt/.ttml/.dfxp file, or a caption URL in the page's own data -- and these are
# read the same way on any site. A page with none: play it and listen (listen_internal_audio).
_CAPTION_URL = re.compile(r"""https?:(?:\\?/){2}[^"'\s<>]+?(?:\.(?:vtt|srt|ttml|dfxp)\b[^"'\s<>]*|"""
                          r"""(?:timedtext|caption|subtitle)[^"'\s<>]*)""", re.I)
_TRACK = re.compile(r"<track\b[^>]*>", re.I)


def caption_tracks(page: str, base: str = ""):
    """Caption URLs a page publishes, as [(url, language)], <track> elements first."""
    from urllib.parse import urljoin
    out, seen = [], set()

    def add(u, lang=""):
        u = html.unescape(u).replace("\\u0026", "&").replace("\\/", "/").replace("\\u003d", "=")
        u = urljoin(base, u) if base else u
        if u not in seen:
            seen.add(u)
            out.append((u, (lang or "").lower()))
    for tag in _TRACK.findall(page or ""):
        src = re.search(r'\bsrc\s*=\s*["\']([^"\']+)', tag, re.I)
        kind = re.search(r'\bkind\s*=\s*["\']([^"\']+)', tag, re.I)
        if src and (not kind or kind.group(1).lower() in ("captions", "subtitles")):
            lang = re.search(r'\bsrclang\s*=\s*["\']([^"\']+)', tag, re.I)
            add(src.group(1), lang.group(1) if lang else "")
    for m in _CAPTION_URL.finditer(page or ""):
        u = m.group(0)
        lang = re.search(r"[?&](?:lang|language|tlang|hl)=([A-Za-z-]+)", html.unescape(u).replace("\\u0026", "&"))
        add(u, lang.group(1) if lang else "")
    return out


def caption_text(raw: str):
    """WebVTT, SRT, TTML/DFXP or timed-text XML -> the spoken lines, in order, repeats and cues dropped."""
    body = raw or ""
    if "<" in body and re.search(r"<(tt|transcript|timedtext|p|text)\b", body, re.I):
        parts = re.findall(r"<(?:p|text|s)\b[^>]*>(.*?)</(?:p|text|s)>", body, re.I | re.S)
        lines = [html.unescape(re.sub(r"<[^>]+>", " ", x)) for x in parts]
    else:
        lines = []
        for ln in body.splitlines():
            s = ln.strip()
            if (not s or s.upper().startswith(("WEBVTT", "NOTE", "STYLE", "REGION", "KIND:", "LANGUAGE:"))
                    or s.isdigit() or "-->" in s):
                continue
            lines.append(html.unescape(re.sub(r"<[^>]+>", "", s)))
    out = []
    for x in lines:
        x = " ".join(x.split())
        if x and not re.fullmatch(r"\[[^\]]*\]|\([^)]*\)", x) and (not out or out[-1] != x):
            out.append(x)
    return out


def video_transcript(url: str, language: str = "en"):
    """The spoken words of a video on any site, from the captions its page publishes."""
    target, why = public_url(url)
    if not target:
        return {"ok": False, "error": why}
    try:
        page, _ctype, final = _get(target)
    except Exception as e:
        return {"ok": False, "error": f"could not fetch the page: {type(e).__name__}: {str(e)[:160]}"}
    tracks = caption_tracks(page, final)
    if not tracks:
        return {"ok": False, "error": "this page publishes no captions",
                "try": "play the video and use listen_internal_audio to hear what is said"}
    want = (language or "en").lower()
    tracks.sort(key=lambda t: (not t[1].startswith(want), not t[1].startswith("en"), not t[1]))
    for cap_url, _lang in tracks[:4]:
        ok, why = public_url(cap_url)
        if not ok:
            continue
        try:
            raw, _c, _f = _get(cap_url)
        except Exception:
            continue
        lines = caption_text(raw)
        if lines:
            text, cut = _trim(" ".join(lines))
            return {"ok": True, "url": final, "captions": cap_url, "text": text,
                    **({"truncated": True} if cut else {})}
    return {"ok": False, "error": "the page lists captions, but none could be read",
            "try": "play the video and use listen_internal_audio to hear what is said"}


# ---- feeds ------------------------------------------------------------------------------
def read_feed(url: str, limit: int = 10):
    target, why = public_url(url)
    if not target:
        return {"ok": False, "error": why}
    try:
        import feedparser
    except ImportError:
        return {"ok": False, "error": "feedparser is not installed (pip install feedparser)"}
    try:
        raw, _ctype, final = _get(target)
    except Exception as e:
        return {"ok": False, "error": f"could not fetch the feed: {type(e).__name__}: {str(e)[:160]}"}
    feed = feedparser.parse(raw)
    if not feed.entries:
        return {"ok": False, "error": "no feed items found at that address (is it an RSS or Atom feed?)"}
    items = []
    for e in feed.entries[:max(1, min(int(limit or 10), 30))]:
        summary = html_to_text(e.get("summary", "") or "")[1]
        items.append({"title": " ".join(str(e.get("title", "")).split()), "link": e.get("link", ""),
                      "published": e.get("published", "") or e.get("updated", ""), "summary": summary[:400]})
    return {"ok": True, "feed": " ".join(str(feed.feed.get("title", "")).split()), "url": final, "items": items}
