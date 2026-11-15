"""Wikipedia / Wikidata access: async, HTTP/2, one shared client, one shared rate limit.

Wikimedia API limits (mediawiki.org/wiki/Wikimedia_APIs/Rate_limits, 2026): 10 requests/min for a client identified
only by its IP, 200/min with a User-Agent that carries contact information (XL_CONTACT), at most 3 concurrent.
Every request here goes through one limiter: 3 at a time, 150/min refill with a burst of 60 (a cold comparison plus
the edition ranking is ~55 requests). A 429/503 pauses all requests for its Retry-After (at least 5 s).
The limiter is per process: modal_app.py runs one container, so it is global."""
import asyncio, re, time, urllib.parse

import httpx

from .config import UA

_client = None
RATE_PER_MIN, BURST, CONCURRENT = 150, 60, 3


def client():
    global _client
    if _client is None:  # keeps server-set cookies, as the rate-limit page asks of clients without OAuth
        _client = httpx.AsyncClient(http2=True, timeout=httpx.Timeout(20, connect=4), headers={"User-Agent": UA, "Api-User-Agent": UA},
                                    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
                                    follow_redirects=True)
    return _client


class _Limiter:
    def __init__(self):
        self.sem, self.lock = None, None
        self.tokens, self.at, self.pause_until = float(BURST), time.monotonic(), 0.0

    async def __aenter__(self):
        if self.sem is None: self.sem, self.lock = asyncio.Semaphore(CONCURRENT), asyncio.Lock()
        await self.sem.acquire()
        async with self.lock:  # one waiter at a time takes the next token
            while True:
                now = time.monotonic()
                if now < self.pause_until:
                    await asyncio.sleep(self.pause_until - now); continue
                self.tokens = min(BURST, self.tokens + (now - self.at) * RATE_PER_MIN / 60); self.at = now
                if self.tokens >= 1:
                    self.tokens -= 1; return self
                await asyncio.sleep((1 - self.tokens) * 60 / RATE_PER_MIN)

    async def __aexit__(self, *exc):
        self.sem.release()

    def back_off(self, secs):
        self.pause_until = max(self.pause_until, time.monotonic() + secs)


limit = _Limiter()
stats = {"requests": 0, "throttled": 0}


async def _get(url, **kw):
    """GET through the shared limiter. Retries timeouts, and 429/503 after Retry-After (all requests wait)."""
    for attempt in range(4):
        try:
            async with limit:
                stats["requests"] += 1
                r = await client().get(url, **kw)
        except (httpx.TimeoutException, httpx.TransportError):
            if attempt == 3: raise
            await asyncio.sleep(0.3 * (attempt + 1)); continue
        if r.status_code not in (429, 503) or attempt == 3: return r
        stats["throttled"] += 1
        try: wait = float(r.headers.get("retry-after", 0))
        except ValueError: wait = 0
        limit.back_off(min(60, max(5, wait, 5 * 2 ** attempt)))
    return r


# sitelink keys that are not language editions of Wikipedia (Commons, Wikispecies, ...); simple = Simple English
NOT_EDITIONS = {"commons", "species", "meta", "wikidata", "mediawiki", "sources", "wikimania", "outreach", "incubator",
                "foundation", "wikifunctions", "simple"}


async def all_sitelinks(qid):
    """{lang: title} for every Wikipedia language edition of the item."""
    r = await _get("https://www.wikidata.org/w/api.php", params={
        "action": "wbgetentities", "ids": qid, "props": "sitelinks", "format": "json"})
    r.raise_for_status()
    sl = r.json().get("entities", {}).get(qid, {}).get("sitelinks", {})
    return {k[:-4].replace("_", "-"): v["title"] for k, v in sl.items()
            if re.fullmatch(r"[a-z_]+wiki", k) and k[:-4] not in NOT_EDITIONS}


# Ranking requests one edition at a time is the expensive step (Finland has ~300 editions). Only the editions of these
# Wikipedias, the largest by articles and active editors, are ranked, at most MAX_RANKED per article.
BIG = ("en de fr es ja ru it zh pt pl nl ar fa uk sv he id vi ko tr cs hu ca no fi ro sr el da bg et lt sk sl hr eo "
       "hi th ms eu uz kk hy ka be lv az ta bn ur gl nn").split()
MAX_RANKED = 40


def rank_candidates(langs):
    order = {l: i for i, l in enumerate(BIG)}
    return sorted(langs, key=lambda l: order.get(l, len(BIG)))[:MAX_RANKED]


async def weight(lang, title):
    """How much an edition's editors invest in the article: external links (≈ references, capped at 500) and bytes.
    None if the page is missing; "failed" if the request failed (not cached, tried again next time)."""
    try:
        r = await _get(f"https://{lang}.wikipedia.org/w/api.php", params={
            "action": "query", "prop": "info|extlinks", "ellimit": "max", "titles": title, "redirects": 1,
            "format": "json", "formatversion": 2, "maxlag": 5})
        if r.status_code != 200: return "failed"
        pages = r.json().get("query", {}).get("pages", [])
    except Exception:
        return "failed"
    if not pages or pages[0].get("missing") or "length" not in pages[0]: return None
    return {"refs": len(pages[0].get("extlinks", [])), "bytes": pages[0]["length"]}


async def qid_for(lang, title):
    r = await _get(f"https://{lang}.wikipedia.org/w/api.php", params={
        "action": "query", "prop": "pageprops", "ppprop": "wikibase_item", "titles": title, "redirects": 1,
        "format": "json", "formatversion": 2})
    pages = r.json().get("query", {}).get("pages", [])
    return pages[0].get("pageprops", {}).get("wikibase_item") if pages else None


async def latest_rev(lang, title):
    r = await _get(f"https://{lang}.wikipedia.org/w/api.php", params={
        "action": "query", "prop": "info", "titles": title, "redirects": 1, "format": "json", "formatversion": 2,
        "maxlag": 5})
    pages = r.json().get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing"): return None
    return {"title": pages[0]["title"], "rev": pages[0]["lastrevid"], "touched": pages[0].get("touched")}


async def latest_revs(titles):
    """{lang: title} -> {lang: {title, rev, touched}} in parallel."""
    langs = list(titles)
    res = await asyncio.gather(*(latest_rev(l, titles[l]) for l in langs), return_exceptions=True)
    return {l: r for l, r in zip(langs, res) if isinstance(r, dict)}


async def parsoid_html(lang, title):
    """Today's Parsoid HTML and its revision id (from the ETag)."""
    t = urllib.parse.quote(title.replace(" ", "_"), safe="")
    r = await _get(f"https://{lang}.wikipedia.org/api/rest_v1/page/html/{t}")
    r.raise_for_status()
    m = re.search(r'"?(\d+)/', r.headers.get("etag", ""))
    return r.text, int(m.group(1)) if m else None
