"""Source check for one fact conflict: the references each edition cites at the disputed sentence, plus a web search
(Wikipedia and its mirrors excluded), then the LLM says which edition the sources support. Cached in MariaDB."""
import asyncio, html, json, re, urllib.parse

import httpx

from . import db, wiki
from .config import LANG_NAME, setting
from .kimi import chat_json
from .parse import refs_at
from .prompts import P_VERIFY
from .util import WIKI_DOMAINS, best_window, claim_terms, html_text, locate

BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
_web = None


def web():
    global _web
    if _web is None:
        _web = httpx.AsyncClient(timeout=12, follow_redirects=True, headers={"User-Agent": BROWSER_UA},
                                 limits=httpx.Limits(max_connections=20))
    return _web


def _clean(pairs, n):
    hits = []
    for u, title in pairs:
        u = html.unescape(u)
        if u.startswith("//"): u = "https:" + u
        if u.startswith("http") and not WIKI_DOMAINS.search(u) and u not in [h["url"] for h in hits]:
            hits.append({"url": u, "title": html.unescape(re.sub("<.*?>", "", title)).strip()})
        if len(hits) >= n: break
    return hits


_ddg_lock = None
_ddg_last = [0.0]


async def _ddg(query):
    global _ddg_lock
    _ddg_lock = _ddg_lock or asyncio.Lock()
    async with _ddg_lock:
        import time as _t
        wait = 1.2 - (_t.time() - _ddg_last[0])
        if wait > 0: await asyncio.sleep(wait)
        _ddg_last[0] = _t.time()
        r = await web().get("https://html.duckduckgo.com/html/", params={"q": query})
    if r.status_code != 200: return []          # 202 = "anomaly" page: rate limited
    out = []
    for href, title in re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', r.text, re.S):
        m = re.search(r"uddg=([^&]+)", href)
        out.append((urllib.parse.unquote(m.group(1)) if m else href, title))
    return out




# Wikipedia, its sister projects and its copies: excluded at Exa's side, and filtered again by WIKI_DOMAINS in _clean
EXA_EXCLUDE = ["wikipedia.org", "wikimedia.org", "wikidata.org", "wiktionary.org", "wikisource.org", "wikibooks.org",
               "wikinews.org", "wikiquote.org", "wikivoyage.org", "wikiversity.org", "wikiwand.com", "dbpedia.org",
               "wiki2.org", "wikizero.com", "wikimili.com", "kiwix.org", "grokipedia.com", "imtqy.com", "clever-geek.ru",
               "newworldencyclopedia.org", "infogalactic.com", "everybodywiki.com", "alchetron.com", "justapedia.org",
               "explained.today", "detailedpedia.com", "academic.ru", "en-academic.com", "thefreedictionary.com",
               "fandom.com", "wikiwix.com", "bunkeratlas.com", "zproxy.org", "exa.ai"]


async def _exa(query, n):
    """Exa search API (EXA_API_KEY). Returns page text with each hit, so those pages need no separate fetch."""
    r = await web().post("https://api.exa.ai/search", headers={"x-api-key": setting("EXA_API_KEY")}, timeout=20, json={
        "query": query, "numResults": n + 4, "type": "auto", "excludeDomains": EXA_EXCLUDE,
        "contents": {"text": {"maxCharacters": 20000}}})
    r.raise_for_status()
    hits = []
    for x in r.json().get("results", []):
        u = x.get("url") or ""
        if not u.startswith("http") or WIKI_DOMAINS.search(u) or u in [h["url"] for h in hits]: continue
        hits.append({"url": u, "title": (x.get("title") or u).strip(), "text": x.get("text") or ""})
        if len(hits) >= n: break
    return hits


async def search(query, n=4, engine=None):
    """Exa when EXA_API_KEY is set (a real API: no bot walls from datacenter IPs), else DuckDuckGo, retried with
    backoff (it rate-limits bursts). Wikipedia and its mirrors are removed either way.
    No Bing fallback: scraped Bing serves bot-degraded results (generic country/travel/login pages), which then
    looked like sources."""
    if engine == "exa" or (engine is None and setting("EXA_API_KEY")):
        try:
            hits = await _exa(query, n)
            if hits or engine == "exa": return hits
        except Exception as e:
            print("exa search failed" + ("" if engine == "exa" else ", falling back to DuckDuckGo") + ":", str(e)[:200])
            if engine == "exa": return []      # forced (comparison): no silent fallback
    q = query + " -wikipedia"
    for fn, wait in ((_ddg, 0), (_ddg, 2.5), (_ddg, 6)):
        if wait: await asyncio.sleep(wait)
        try:
            hits = _clean(await fn(q), n)
        except Exception:
            hits = []
        if hits: return hits
    return []


_BAD_TITLE = re.compile(r"\b(403|404|410|429|500|502|503)\b|forbidden|not found|access denied|just a moment|attention required|"
                        r"captcha|are you a robot|page unavailable|error|enable javascript|log ?in|sign ?in|subscribe", re.I)


async def fetch(url):
    """-> (title, text) or (None, reason). HTTP errors, bot walls and near-empty pages are failures."""
    try:
        r = await web().get(url)
        ctype = r.headers.get("content-type", "")
        if "pdf" in ctype.lower() or url.lower().endswith(".pdf"): return None, "PDF (not parsed)"
        if r.status_code >= 400: return None, f"HTTP {r.status_code}"
        title, text = html_text(r.text[:3_000_000])
        if _BAD_TITLE.search(title or "") and len(text) < 3000: return None, f"error page: {title[:60]}"
        if len(text) < 400: return None, "almost no text (JavaScript page?)"
        return title, text
    except Exception as e:
        return None, f"fetch failed: {str(e)[:100]}"


async def fetch_with_archive(urls):
    """Try each URL a citation gives (original, then its archived copy), then the Wayback Machine."""
    tried = []
    for u in urls[:2]:
        title, text = await fetch(u)
        if title is not None: return u, title, text
        tried.append(text)
    if urls and "web.archive.org" not in urls[0]:
        u = f"https://web.archive.org/web/2026/{urls[0]}"
        title, text = await fetch(u)
        if title is not None: return u, title, text
    return urls[0] if urls else "", None, "; ".join(tried)


P_QUERIES = """Language editions of Wikipedia disagree on a fact. Write web search queries that would find an independent,
reliable source (news, government, statistics office, academic) that settles it.

Article topic: {topic}
Disputed point: {what}
{positions}

Reply with JSON only: {{"queries": ["short English query, at most 8 words, no quotes", "a second, different short query",
"the same idea in {other_lang}, at most 8 words"]}}"""


# words the LLM's claim paraphrases always contain ("The Finnish edition states that approximately ...") - they say
# nothing about the subject, so a travel page about Finland must not count them as relevance
_FILLER = {w.lower() for w in LANG_NAME.values()} | {
    "edition", "editions", "states", "stated", "says", "claims", "claimed", "reports", "reported", "mentions",
    "according", "approximately", "around", "roughly", "total", "number", "people", "other", "wikipedia", "article",
    "gives", "lists", "writes", "places", "describes", "notes", "whereas", "instead"}


def _subject_terms(terms):
    return [t for t in terms if len(t) > 4 and t not in _FILLER and not any(c.isdigit() for c in t)]


def _relevance(text, f, terms):
    """-> (score, relevant). A page is relevant if it has one of the disputed values, or 3+ distinct subject words."""
    low = text.lower()
    flat = re.sub(r"(?<=\d)[,.   ](?=\d{3})", "", low)
    vals = {re.sub(r"\D", "", v) for p in f["positions"] for v in re.findall(r"\d[\d,. ]*\d|\d", p.get("value", ""))}
    val_hits = sum(1 for v in vals if len(v) >= 2 and v in flat)
    word_hits = sum(1 for t in _subject_terms(terms) if t in low)
    return 3 * val_hits + word_hits, val_hits >= 1 or word_hits >= 3


async def verify(fid, engine=None, cache=True, queries=None):
    """engine: None = Exa if EXA_API_KEY is set, else DuckDuckGo; "exa" / "ddg" to force one (comparisons).
    cache=False neither reads nor writes the MariaDB cache. queries: reuse given search queries instead of asking
    the model (so two engines can be compared on the same queries)."""
    cached = await db.source_check(fid) if cache else None
    if cached:
        yield "verdict", {**cached, "cached": True}
        return
    f, qid, pivot = await db.finding(fid)
    if not f:  # findings are saved when their comparison finishes; a click while it streams waits for that
        yield "step", {"text": "Waiting for the comparison to finish…"}
        for _ in range(30):
            await asyncio.sleep(1)
            f, qid, pivot = await db.finding(fid)
            if f: break
    if not f:
        yield "error", {"message": "This finding is out of date: the article changed since it was found. "
                                   "Reopen the panel to see the current findings."}
        return
    if f["kind"] != "fact":
        yield "error", {"message": "Only differing facts can be checked against sources."}
        return
    pages = await db.pages(qid)
    topic = re.sub(r"\s*\(.*?\)$", "", pages.get("en", {}).get("title") or f["positions"][0]["title"])
    positions = "\n".join(f'({p["lang"]}) {LANG_NAME.get(p["lang"], p["lang"])} Wikipedia: {p.get("value", "")}: {p["claim"]}\n'
                          f'    original wording: "{p["quote"]}"' for p in f["positions"])
    other = next((p["lang"] for p in f["positions"] if p["lang"] != "en"), "en")

    yield "step", {"text": "Collecting the references each edition cites, and writing search queries"}
    cited = []
    for p in f["positions"]:
        row = await db.run(lambda c: (c.execute("SELECT text, refs FROM xl_para WHERE hash=%s", (p["hash"],)), c.fetchone())[1])
        if not row: continue
        para = {"text": row[0], "refs": json.loads(row[1] or "[]")}
        span = locate(para["text"], p["quote"]) or (0, len(para["text"]))
        refs, _ = refs_at(para, span, pages.get(p["lang"], {}).get("notes", {}))
        for r in refs:
            if r["urls"] and r["urls"][0] not in [c["urls"][0] for c in cited]:
                cited.append({"urls": r["urls"], "kind": f"cited by {p['lang']}", "citation": r["text"]})
    if not queries:
        qres, _ = await chat_json(P_QUERIES.format(topic=topic, what=f["what"], positions=positions,
                                                   other_lang=LANG_NAME.get(other, other)), max_tokens=200)
        queries = [q for q in (qres or {}).get("queries", []) if isinstance(q, str) and q.strip()][:3]
        if not queries: queries = [f"{topic} {f['what']}"[:100]]

    yield "step", {"text": f"{len(cited)} cited sources · searching: “{queries[0]}”"}
    hits = []
    for q in queries:
        for h in await search(q, n=4, engine=engine):
            if h["url"] not in [x["url"] for x in hits]: hits.append({**h, "query": q})
        if len(hits) >= 8: break

    yield "step", {"text": f"Reading {len(cited) + len(hits)} pages"}
    terms = claim_terms(f["what"], *(p["claim"] for p in f["positions"]), *(p.get("value", "") for p in f["positions"]))
    got_cited = await asyncio.gather(*(fetch_with_archive(c["urls"]) for c in cited[:6]))
    async def page(h):  # Exa hits carry their text already
        if len(h.get("text") or "") >= 400: return h["title"], h["text"]
        return await fetch(h["url"])
    got_hits = await asyncio.gather(*(page(h) for h in hits[:10]))
    cands, skipped = [], 0
    for c, (u, title, text) in zip(cited, got_cited):
        if title is None: skipped += 1; continue
        cands.append({"url": u, "title": title, "kind": c["kind"], "text": text, "score": _relevance(text, f, terms)[0] + 2})
    for h, (title, text) in zip(hits, got_hits):
        if title is None: skipped += 1; continue
        sc, ok = _relevance(text, f, terms)
        if not ok: skipped += 1; continue           # does not mention the disputed values or the subject
        cands.append({"url": h["url"], "title": title, "kind": "search", "text": text, "score": sc})
    kept = sorted(cands, key=lambda c: -c["score"])[:5]
    for c in kept: c["excerpt"] = best_window(c.pop("text"), terms, 2000)
    if not kept:
        yield "verdict", {"verdict": "no sources", "explanation": f"No readable page discussed this ({skipped} pages were "
                          "errors, bot walls or off-topic).", "sources": [], "cited": len(cited), "queries": queries}
        return
    yield "step", {"text": f"Asking the model what {len(kept)} sources say ({skipped} unreadable or off-topic skipped)"}
    src = "\n\n".join(f"[S{i}] {s['title']} - {s['url']} ({s['kind']})\n{s['excerpt']}" for i, s in enumerate(kept, 1))
    v, u = await chat_json(P_VERIFY.format(what=f["what"], positions=positions, sources=src), max_tokens=800)
    v = v or {"verdict": "unclear", "explanation": "The model's answer could not be read."}
    m = re.match(r"S(\d+)", str(v.get("source", "")))
    res = {**v, "source_url": kept[int(m.group(1)) - 1]["url"] if m and 0 < int(m.group(1)) <= len(kept) else None,
           "sources": [{"url": s["url"], "title": s["title"], "kind": s["kind"]} for s in kept], "cited": len(cited),
           "queries": queries, "skipped": skipped, "usd": round(u.get("usd", 0), 4)}
    if cache and res.get("verdict") not in ("unclear", "no sources"):  # keep inconclusive results uncached, so a retry can do better
        await db.put_source_check(fid, res)
    yield "verdict", res
