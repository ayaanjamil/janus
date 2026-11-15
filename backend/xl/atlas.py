"""The atlas (viz/index.html): one JSON document describing everything in the database.

Positions come from xl_para_map. viz/export.py lays out all paragraphs with UMAP; paragraphs added later by /check are
placed here, next to their nearest already-placed paragraphs according to the MariaDB vector index."""
import asyncio, json, random, time
from collections import defaultdict
from datetime import datetime

from . import db

FOREVER = datetime(2038, 1, 1)
K_NN = 4            # neighbours in other languages kept per paragraph
_cache = {"gen": None, "at": 0.0, "body": None, "texts": None}
_build_lock = asyncio.Lock()
_place_lock = asyncio.Lock()
placing = {"left": 0, "done": 0}


def ts(d): return None if d is None or d >= FOREVER else round(d.timestamp(), 1)


def build(c):
    """Read the whole database into the atlas document (synchronous, on one cursor)."""
    c.execute("""SELECT p.hash, p.lang, LEFT(p.text, 280), m.x, m.y, m.nn, m.how, m.placed
                 FROM xl_para p JOIN xl_para_map m ON m.hash = p.hash""")
    paras = c.fetchall()
    c.execute("SELECT COUNT(*) FROM xl_para p LEFT JOIN xl_para_map m ON m.hash = p.hash WHERE m.hash IS NULL")
    unplaced = c.fetchone()[0]
    c.execute("SELECT qid, lang, title, rev_id, row_start, row_end FROM xl_page FOR SYSTEM_TIME ALL")
    pages = c.fetchall()
    c.execute("SELECT qid, lang, pos, section, hash, row_start, row_end FROM xl_page_para FOR SYSTEM_TIME ALL")
    pp = c.fetchall()
    c.execute("SELECT id, qid, pivot, kind, payload, cluster_key, row_start, row_end FROM xl_finding FOR SYSTEM_TIME ALL")
    fnd = c.fetchall()
    c.execute("SELECT created, in_tok, out_tok FROM xl_verdict")
    ver = c.fetchall()
    try:
        c.execute("SELECT qid, theme FROM xl_theme")
        theme = dict(c.fetchall())
    except Exception:  # noqa: BLE001  (table not created yet: no themes)
        theme = {}

    where = {}
    for qid, lang, pos, sec, h, rs, re in sorted(pp, key=lambda r: r[6]):
        where[h] = (qid, sec, re >= FOREVER)
    qids = sorted({w[0] for w in where.values()} | {p[0] for p in pages})
    qi = {q: i for i, q in enumerate(qids)}
    idx = {r[0]: i for i, r in enumerate(paras)}

    points, texts = [], []
    for h, lang, text, x, y, nn, how, placed in paras:
        q, sec, cur = where.get(h, (None, "", False))
        nbrs = [[idx[n], s] for n, s in json.loads(nn or "[]") if n in idx]
        points.append([round(x, 4), round(y, 4), lang, qi.get(q, -1), sec, None, nbrs, int(cur),
                       round(placed.timestamp()) if how == "knn" else 0])
        texts.append(text)

    arts = defaultdict(dict)
    for qid, lang, title, rev, rs, re in pages:
        e = arts[qid].setdefault(lang, {"title": title, "revs": []})
        e["revs"].append({"rev": rev, "from": ts(rs), "to": ts(re)})
        if re >= FOREVER: e["title"] = title
    counts = defaultdict(int)
    for qid, lang, *_, re in pp:
        if re >= FOREVER: counts[(qid, lang)] += 1
    articles = []
    for q in qids:
        eds = arts.get(q, {})
        for l, e in eds.items(): e["paras"] = counts[(q, l)]
        name = (eds.get("en") or next(iter(eds.values()), {"title": q}))["title"]
        articles.append({"qid": q, "name": name, "editions": eds, "theme": theme.get(q)})

    seen = {}
    for fid, qid, pivot, kind, payload, ck, rs, re in fnd:
        p = json.loads(payload)
        key = (qid, ck, p.get("what"), re >= FOREVER)
        if key in seen:
            seen[key]["pivots"].append(pivot); continue
        seen[key] = {"id": fid, "a": qi.get(qid, -1), "kind": kind, "what": p.get("what"), "pivots": [pivot],
                     "favours": p.get("favours"), "why": p.get("explanation"), "from": ts(rs), "to": ts(re),
                     "pos": [{"lang": x["lang"], "value": x.get("value"), "quote": x.get("quote"),
                              "section": x.get("section"), "p": idx.get(x.get("hash"), -1)} for x in p["positions"]]}

    ev = defaultdict(lambda: defaultdict(int))
    for rows, k in ((pp, "para"), (pages, "page"), (fnd, "find")):
        for r in rows:
            ev[ts(r[-2])][k + "_in"] += 1
            if r[-1] < FOREVER: ev[ts(r[-1])][k + "_out"] += 1
    for created, *_ in ver:
        ev[ts(created)]["verdict"] += 1

    return {"generated": round(time.time()), "gen": db.GEN[0], "unplaced": unplaced, "articles": articles,
            "themes": sorted({t for t in theme.values()}), "points": points, "findings": [f for f in seen.values() if f["to"] is None],
            "resolved": [f for f in seen.values() if f["to"] is not None],
            "history": sorted([[t, dict(v)] for t, v in ev.items()], key=lambda r: r[0]),
            "tokens": [sum(v[1] or 0 for v in ver), sum(v[2] or 0 for v in ver)], "verdicts": len(ver),
            "texts": texts}


async def document(min_age=10.0):
    """The atlas JSON, rebuilt when the database changed (at most every `min_age` seconds); starts placing new
    paragraphs in the background. Returns (gen, body). The paragraph texts (~85% of the bytes, only needed on hover)
    are left out of the body (points[i][5] is null) and served by texts(), so the map can draw first."""
    async with _build_lock:
        c = _cache
        if c["body"] is None or (c["gen"] != db.GEN[0] and time.time() - c["at"] > min_age):
            gen = db.GEN[0]
            data = await db.run(build)
            data["gen"] = gen  # the generation this build answers for, same as the X-Atlas-Gen header
            enc = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":")).encode()
            texts = data.pop("texts")
            c.update(gen=gen, at=time.time(), body=enc(data), texts=enc({"gen": gen, "texts": texts}))
            if data["unplaced"] and not _place_lock.locked():
                asyncio.create_task(place_new())
        return c["gen"], c["body"]


async def texts():
    """Paragraph texts in point order, from the same build as the last document(): {"gen": ..., "texts": [...]}."""
    await document()
    return _cache["gen"], _cache["texts"]


async def place_new(batch=400, parallel=6):
    """Put paragraphs that have no map position next to their nearest placed paragraphs (MariaDB HNSW search)."""
    async with _place_lock:
        while True:
            todo = await db.run(lambda c: (c.execute(
                f"""SELECT p.hash, p.lang, p.emb FROM xl_para p LEFT JOIN xl_para_map m ON m.hash = p.hash
                    WHERE m.hash IS NULL LIMIT {batch}"""), c.fetchall())[1])
            placing.update(left=len(todo))
            if not todo: return
            sem = asyncio.Semaphore(parallel)

            async def one(h, lang, emb):
                def f(c):
                    c.execute("SET SESSION mhnsw_ef_search = 100")
                    c.execute("""SELECT hash, lang, VEC_DISTANCE_COSINE(emb, %s) AS d FROM xl_para
                                 WHERE hash <> %s ORDER BY d LIMIT 24""", (emb, h))
                    hits = c.fetchall()
                    if not hits: return None
                    c.execute(f"SELECT hash, x, y FROM xl_para_map WHERE hash IN ({db.ph(len(hits))})", [x[0] for x in hits])
                    xy = {k: (x, y) for k, x, y in c.fetchall()}
                    near = [(xy[k], 1 - float(d)) for k, _, d in hits if k in xy][:8]
                    if not near: return None
                    w = [max(s, 0.01) ** 8 for _, s in near]
                    x = sum(p[0] * wi for (p, _), wi in zip(near, w)) / sum(w) + random.uniform(-.004, .004)
                    y = sum(p[1] * wi for (p, _), wi in zip(near, w)) / sum(w) + random.uniform(-.004, .004)
                    nn = [[k, round(1 - float(d), 3)] for k, l, d in hits if l != lang][:K_NN]
                    return (h, x, y, json.dumps(nn))
                async with sem:
                    return await db.run(f)

            rows = [r for r in await asyncio.gather(*(one(*t) for t in todo)) if r]
            if rows:
                await db.run(lambda c: c.executemany(
                    "INSERT IGNORE INTO xl_para_map(hash, x, y, nn, how) VALUES (%s,%s,%s,%s,%s)", [r + ('knn',) for r in rows]))
                placing["done"] += len(rows)
                db.bump()
            if len(rows) < len(todo): return  # the rest have no placed neighbour yet
