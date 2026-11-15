"""The live comparison, as an async generator of events (sent to the browser as server-sent events).

  resolve editions -> revisions -> fetch only changed editions -> paragraphs -> embed only new paragraphs (Modal)
  -> align to the edition being read (pivot) -> coverage gaps -> rank clusters -> cached verdicts / LLM (config.PROVIDER) -> findings
"""
import asyncio, hashlib, re, time
from collections import OrderedDict

import numpy as np

from . import db, kimi, wiki
from .config import EXTRA_DEFAULT, LEGACY_MODELS, MODEL, LANG_NAME, LANGS_DEFAULT, MAX_CLUSTERS, MAX_PARAS, MIN_COS, PROMPT_VER
from .parse import paragraphs
from .prompts import P_CLUSTER, passages_block
from .util import locate

_embedder = None
_lru = OrderedDict()   # finished results: replayed without touching Wikipedia, Modal or the database


async def embed(texts):
    global _embedder
    if not texts: return np.zeros((0, 1024), np.float32), 0.0
    if _embedder is None:
        import modal
        _embedder = modal.Cls.from_name("xlang-embed", "Embedder")()
    parts = [texts[i:i + 400] for i in range(0, len(texts), 400)]
    res = await asyncio.gather(*(_embedder.encode.remote.aio(p) for p in parts))
    E = np.concatenate([np.frombuffer(r["E"], np.float32).reshape(r["n"], 1024) for r in res])
    return E, sum(r["secs"] for r in res)


def sha(*parts): return hashlib.sha1("|".join(parts).encode()).hexdigest()


def num_divergence(members):
    """True if two members both state numbers, share at least one (same event/year) and differ in others."""
    sets = [set(m["nums"]) for m in members if m["nums"]]
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            a, b = sets[i], sets[j]
            if a != b and (a & b) and (a - b) and (b - a): return True
    return False


def _section_groups(paras, idx, k=6):
    groups = OrderedDict()
    for i in idx:
        s = paras[i]["section"] or "(intro)"
        g = groups.setdefault(s, {"section": s, "count": 0, "sample": paras[i]["text"][:220], "hash": paras[i]["hash"]})
        g["count"] += 1
    return sorted(groups.values(), key=lambda g: -g["count"])[:k]


def build_findings(cluster, verdict, pivot):
    """Model output -> findings whose quotes really occur in the paragraphs (the quote guard)."""
    by_lang = {m["lang"]: m for m in cluster["members"]}
    out = []

    def span(lang, quote):
        m = by_lang.get(lang)
        if not m or not quote: return None
        s = locate(m["text"], quote)
        return (m, m["text"][s[0]:s[1]]) if s else None

    for k, c in enumerate((verdict or {}).get("fact_conflicts") or []):
        if not isinstance(c, dict): continue
        pos = []
        for p in c.get("positions") or []:
            if not isinstance(p, dict): continue
            got = span(p.get("lang"), p.get("quote"))
            if got and p["lang"] not in [x["lang"] for x in pos]:
                m, q = got
                pos.append({"lang": m["lang"], "title": m["title"], "section": m["section"], "hash": m["hash"],
                            "value": str(p.get("value", ""))[:80], "claim": str(p.get("claim", ""))[:300], "quote": q})
        norm = {re.sub(r"[^\w]", "", x["value"].lower()) for x in pos if x["value"]}
        if len(pos) < 2 or len(norm) < 2: continue  # all editions agree: not a conflict
        fid = sha(cluster["key"], pivot, "f", str(k), c.get("what", ""))[:16]
        out.append({"id": fid, "kind": "fact", "what": str(c.get("what", ""))[:300], "positions": pos,
                    "langs": [p["lang"] for p in pos], "cluster_key": cluster["key"], "pivot": pivot})
    for k, f in enumerate((verdict or {}).get("framing") or []):
        if not isinstance(f, dict): continue
        got = span(f.get("lang"), f.get("quote"))
        if not got: continue
        m, q = got
        cmp = span(f.get("compare_lang"), f.get("compare_quote"))
        pos = [{"lang": m["lang"], "title": m["title"], "section": m["section"], "hash": m["hash"], "quote": q}]
        if cmp:
            pos.append({"lang": cmp[0]["lang"], "title": cmp[0]["title"], "section": cmp[0]["section"],
                        "hash": cmp[0]["hash"], "quote": cmp[1]})
        fid = sha(cluster["key"], pivot, "n", str(k), f.get("what", ""))[:16]
        out.append({"id": fid, "kind": "framing", "what": str(f.get("what", ""))[:300], "positions": pos,
                    "langs": [p["lang"] for p in pos], "favours": str(f.get("favours", ""))[:120],
                    "explanation": str(f.get("explanation", ""))[:500], "cluster_key": cluster["key"], "pivot": pivot})
    return out


async def editions(qid, langs, extra):
    """Titles of the main editions plus the `extra` other editions with the most external links (≈ references), then
    the most bytes. All sitelinks and the ranking are cached together in xl_sitelinks (JSON keys _all, _rank)."""
    links = await db.get_sitelinks(qid)
    if not links or not links.get("_all"):
        links = {**await wiki.all_sitelinks(qid), "_all": True}
        await db.put_sitelinks(qid, links)
    rank = links.setdefault("_rank", {})
    others = wiki.rank_candidates([l for l in links if not l.startswith("_") and l not in langs])
    todo = [l for l in others if l not in rank] if extra else []
    if todo:
        got = await asyncio.gather(*(wiki.weight(l, links[l]) for l in todo))
        rank.update({l: w for l, w in zip(todo, got) if w != "failed"})
        await db.put_sitelinks(qid, links)
    ranked = sorted((l for l in others if rank.get(l)), key=lambda l: (-rank[l]["refs"], -rank[l]["bytes"]))
    extras = ranked[:extra]
    titles = {l: links[l] for l in [*langs, *extras] if l in links}
    return titles, {l: rank[l] for l in extras}


async def check(lang, title=None, qid=None, langs=tuple(LANGS_DEFAULT), analyze="cached", extra=EXTRA_DEFAULT):
    t0 = time.time()
    T = {}
    db.run.ms = 0.0

    def mark(name): T[name] = int((time.time() - t0) * 1000)

    langs = list(dict.fromkeys([lang, *langs]))
    if not qid:
        qid = await wiki.qid_for(lang, title)
        if not qid:
            yield "error", {"message": "This page has no Wikidata item, so its other language editions are unknown."}
            return
    titles, extras = await editions(qid, langs, extra)
    if lang not in titles and title: titles[lang] = title
    revs = await wiki.latest_revs(titles)
    mark("resolve")

    key = (qid, lang, tuple(sorted(revs)), tuple(revs[l]["rev"] for l in sorted(revs)), analyze)
    if key in _lru:
        _lru.move_to_end(key)
        for ev in _lru[key]:
            yield ev[0], ({**ev[1], "timings": {"total": int((time.time() - t0) * 1000), "memory_cache": True}}
                          if ev[0] == "done" else ev[1])
        return

    events = []

    def emit(kind, data):
        events.append((kind, data)); return kind, data

    stored = await db.pages(qid)
    fresh = [l for l in revs if stored.get(l, {}).get("rev") == revs[l]["rev"]]
    stale = [l for l in revs if l not in fresh]
    eds = await db.page_paras(qid, fresh)
    notes = {l: stored[l]["notes"] for l in fresh}
    fetched = await asyncio.gather(*(wiki.parsoid_html(l, revs[l]["title"]) for l in stale), return_exceptions=True)
    for l, r in zip(stale, fetched):
        if isinstance(r, Exception): continue
        ps, nt = paragraphs(r[0], l, MAX_PARAS)
        eds[l], notes[l] = ps, nt
        if r[1]: revs[l]["rev"] = r[1]
    eds = {l: ps for l, ps in eds.items() if ps}
    for l, ps in eds.items():
        for p in ps: p["title"] = revs[l]["title"]
    mark("fetch")
    yield emit("meta", {"qid": qid, "pivot": lang, "editions": [
        {"lang": l, "title": revs[l]["title"], "rev": revs[l]["rev"], "touched": revs[l].get("touched"),
         "paragraphs": len(eds.get(l, [])), "cached": l in fresh, **({"extra": extras[l]} if l in extras else {})}
        for l in [*langs, *extras] if l in revs],
        "missing": [l for l in langs if l not in revs]})
    if lang not in eds or len(eds) < 2:
        yield emit("done", {"timings": T, "findings": 0, "note": "fewer than two editions to compare"})
        return

    # vectors: stored ones from MariaDB, new paragraphs from the Modal embedder
    all_hashes = {p["hash"] for ps in eds.values() for p in ps}
    vecs = await db.embeddings(all_hashes)
    new = [p for l in stale if l in eds for p in eds[l] if p["hash"] not in vecs]
    uniq = list({p["hash"]: p for p in new}.values())
    E, gpu_s = await embed([p["text"] for p in uniq])
    new_vecs = {p["hash"]: E[i] for i, p in enumerate(uniq)}
    vecs.update(new_vecs)
    mark("embed")
    async def store():
        for l in stale:  # one after another: concurrent inserts into the HNSW index deadlock
            if l in eds: await db.save_edition(qid, l, revs[l]["title"], revs[l]["rev"], eds[l], notes[l], new_vecs)
    storing = asyncio.create_task(store())  # in the background; awaited before findings are written

    # align every edition to the pivot
    P = eds[lang]
    EP = np.stack([vecs[p["hash"]] for p in P])
    best = {}
    coverage = []
    for l, ps in eds.items():
        if l == lang: continue
        EL = np.stack([vecs[p["hash"]] for p in ps])
        S = EP @ EL.T
        j = S.argmax(1); s = S.max(1)
        best[l] = (j, s)
        missing = [i for i in range(len(P)) if s[i] < MIN_COS]
        only = [x for x in range(len(ps)) if S[:, x].max() < MIN_COS]
        coverage.append({"lang": l, "title": revs[l]["title"], "paragraphs": len(ps),
                         "matched": len(P) - len(missing), "pivot_paragraphs": len(P),
                         "missing_here": len(missing), "only_here": len(only),
                         "missing_sections": _section_groups(P, missing), "only_sections": _section_groups(ps, only)})
    yield emit("coverage", {"pivot": lang, "editions": coverage})
    mark("align")

    clusters, seen = [], set()
    for i, p in enumerate(P):
        members, cos = [p], []
        for l, (j, s) in best.items():
            if s[i] >= MIN_COS:
                members.append(eds[l][int(j[i])]); cos.append(float(s[i]))
        if len(members) < 2: continue
        hs = tuple(sorted(m["hash"] for m in members))
        if hs in seen: continue
        seen.add(hs)
        div = num_divergence(members)
        clusters.append({"key": sha(*hs, PROMPT_VER, MODEL), "legacy": [sha(*hs, PROMPT_VER, m) for m in LEGACY_MODELS],
                         "members": members, "pivot_hash": p["hash"],
                         "score": float(np.mean(cos)) + (1.0 if div else 0) + 0.08 * len(members), "numeric": div})
    clusters.sort(key=lambda c: -c["score"])
    top = clusters[:MAX_CLUSTERS]
    cached = await db.verdicts([k for c in top for k in (c["key"], *c["legacy"])])
    for c in top:  # a group an earlier model already compared keeps that verdict and its key (same finding ids)
        if c["key"] not in cached:
            c["key"] = next((k for k in c["legacy"] if k in cached), c["key"])
    findings, usage = [], {"in": 0, "out": 0, "usd": 0.0, "calls": 0, "failed": 0}
    for c in top:
        if c["key"] in cached:
            for f in build_findings(c, cached[c["key"]], lang):
                findings.append(f); yield emit("finding", f)
    todo = [c for c in top if c["key"] not in cached]
    yield emit("progress", {"clusters": len(clusters), "checked": len(top), "cached": len(top) - len(todo),
                            "pending": len(todo) if analyze != "all" else 0, "running": len(todo) if analyze == "all" else 0})
    mark("cached_verdicts")

    if analyze == "all" and todo:
        async def one(c):
            prompt = P_CLUSTER.format(n=len(c["members"]), topic=revs[lang]["title"],
                                      passages=passages_block(c["members"], LANG_NAME))
            res, u = await kimi.chat_json(prompt)
            if res is not None:
                await db.put_verdict(c["key"], MODEL, res, u["in"], u["out"], u["ms"])
            return c, res, u
        first = True
        for fut in asyncio.as_completed([one(c) for c in todo]):
            c, res, u = await fut
            if first: mark("first_llm"); first = False
            usage["in"] += u["in"]; usage["out"] += u["out"]; usage["usd"] += u["usd"]; usage["calls"] += 1
            usage["failed"] += res is None
            for f in build_findings(c, res, lang):
                findings.append(f); yield emit("finding", f)
            yield emit("progress", {"clusters": len(clusters), "checked": len(top), "done_llm": usage["calls"],
                                    "running": len(todo) - usage["calls"]})
        mark("llm")
    await storing
    mark("store")
    complete = (analyze == "all" and not usage["failed"]) or not todo
    added, resolved = await db.sync_findings(qid, lang, findings, complete)
    T["total"] = int((time.time() - t0) * 1000)
    T["db_ms"] = int(db.run.ms)
    done = {"timings": T, "findings": len(findings), "facts": sum(f["kind"] == "fact" for f in findings),
            "framing": sum(f["kind"] == "framing" for f in findings), "complete": complete,
            "new_paragraphs_embedded": len(uniq), "gpu_s": round(gpu_s, 2), "editions_refetched": stale,
            "llm": {**usage, "usd": round(usage["usd"], 4)}, "findings_added": added, "findings_resolved": resolved}
    yield emit("done", done)
    if complete:
        _lru[key] = events
        while len(_lru) > 300: _lru.popitem(last=False)
