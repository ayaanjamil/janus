"""MariaDB access (MariaDB Cloud serverless in production; the laptop MariaDB 12.3 in development).

Short-lived pooled connections, closed after XL_DB_IDLE seconds unused so the serverless database can scale to zero.
Every statement is batched: one query per pipeline step, never one per paragraph."""
import asyncio, json, os, tempfile, threading, time

import numpy as np
import pymysql

from .config import setting

IDLE = int(setting("XL_DB_IDLE", "60"))
_pool, _lock = [], threading.Lock()
_ca_file = None


def _params():
    global _ca_file
    p = dict(host=setting("MDB_HOST", "127.0.0.1"), port=int(setting("MDB_PORT", "3307")),
             user=setting("MDB_USER", "wikirag"), password=setting("MDB_PASSWORD", "wikirag"),
             database=setting("MDB_DATABASE", "xlang"), charset="utf8mb4", autocommit=True, connect_timeout=15,
             read_timeout=60, write_timeout=60)
    pem = setting("MDB_CA_PEM")
    ca = setting("MDB_CA_FILE")
    if pem and not _ca_file:
        f = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False); f.write(pem.replace("\\n", "\n")); f.close()
        _ca_file = f.name
    if pem or ca:
        p["ssl"] = {"ca": _ca_file or ca}
    elif setting("MDB_SSL") == "1":
        import ssl, certifi  # noqa: F401
        p["ssl"] = {"ca": certifi.where()}
    return p


def _get():
    now = time.time()
    with _lock:
        while _pool:
            conn, last = _pool.pop()
            if now - last < IDLE:
                return conn
            try: conn.close()
            except Exception: pass
    return pymysql.connect(**_params())


def _put(conn):
    with _lock: _pool.append((conn, time.time()))


def reaper():
    """Close idle connections (runs in a background thread)."""
    while True:
        time.sleep(15)
        now = time.time()
        with _lock:
            keep = []
            for conn, last in _pool:
                if now - last >= IDLE:
                    try: conn.close()
                    except Exception: pass
                else: keep.append((conn, last))
            _pool[:] = keep


threading.Thread(target=reaper, daemon=True).start()


def _run(fn, tries=3):
    try:
        return _run1(fn)
    except pymysql.err.OperationalError as e:
        if e.args and e.args[0] in (1213, 1205) and tries > 1:  # deadlock / lock wait: retry
            time.sleep(0.2)
            return _run(fn, tries - 1)
        raise


def _run1(fn):
    conn = _get()
    try:
        out = fn(conn.cursor())
        _put(conn)
        return out
    except pymysql.err.OperationalError as e:
        if e.args and e.args[0] in (1213, 1205):
            _put(conn); raise
        try: conn.close()
        except Exception: pass
        conn = pymysql.connect(**_params())
        out = fn(conn.cursor())
        _put(conn)
        return out


async def run(fn):
    t = time.time()
    out = await asyncio.to_thread(_run, fn)
    run.ms += (time.time() - t) * 1000
    return out


run.ms = 0.0


def ph(n): return ",".join(["%s"] * n)


# Bumped on every write the gateway makes, so the atlas page can tell that something changed without querying MariaDB.
GEN = [int(time.time())]


def bump(): GEN[0] += 1


# ---------- queries ----------

async def get_sitelinks(qid, max_age_h=24):  # sitelinks + edition ranking (pipeline.editions)
    def f(c):
        c.execute("SELECT links FROM xl_sitelinks WHERE qid=%s AND fetched > NOW() - INTERVAL %s HOUR", (qid, max_age_h))
        r = c.fetchone()
        return json.loads(r[0]) if r else None
    return await run(f)


async def put_sitelinks(qid, links):
    await run(lambda c: c.execute("REPLACE INTO xl_sitelinks(qid, links) VALUES(%s,%s)", (qid, json.dumps(links))))


async def pages(qid):
    def f(c):
        c.execute("SELECT lang, title, rev_id, notes FROM xl_page WHERE qid=%s", (qid,))
        return {l: {"title": t, "rev": r, "notes": json.loads(n or "{}")} for l, t, r, n in c.fetchall()}
    return await run(f)


async def page_paras(qid, langs):
    """{lang: [{hash, section, text, nums, refs, lang}]} for the stored revision of each edition."""
    if not langs: return {}

    def f(c):
        c.execute(f"""SELECT pp.lang, pp.pos, pp.section, p.hash, p.text, p.nums, p.refs FROM xl_page_para pp
                      JOIN xl_para p ON p.hash = pp.hash WHERE pp.qid=%s AND pp.lang IN ({ph(len(langs))})
                      ORDER BY pp.lang, pp.pos""", (qid, *langs))
        out = {l: [] for l in langs}
        for lang, pos, sec, h, text, nums, refs in c.fetchall():
            out[lang].append({"hash": h, "lang": lang, "section": sec, "text": text, "nums": json.loads(nums or "[]"),
                              "refs": json.loads(refs or "[]")})
        return out
    return await run(f)


async def embeddings(hashes):
    if not hashes: return {}

    def f(c):
        out = {}
        hs = list(hashes)
        for i in range(0, len(hs), 500):
            part = hs[i:i + 500]
            c.execute(f"SELECT hash, emb FROM xl_para WHERE hash IN ({ph(len(part))})", part)
            for h, b in c.fetchall(): out[h] = np.frombuffer(b, dtype=np.float32)
        return out
    return await run(f)


async def save_edition(qid, lang, title, rev, paras, notes, new_vecs):
    """Insert new paragraphs (with vectors), replace the edition's paragraph list, record the revision."""
    def f(c):
        rows = [(p["hash"], lang, p["text"], json.dumps(p["nums"]), json.dumps(p["refs"]), new_vecs[p["hash"]].tobytes())
                for p in paras if p["hash"] in new_vecs]
        for i in range(0, len(rows), 100):
            c.executemany("INSERT IGNORE INTO xl_para(hash, lang, text, nums, refs, emb) VALUES (%s,%s,%s,%s,%s,%s)",
                          rows[i:i + 100])
        c.execute("SELECT pos, hash, section FROM xl_page_para WHERE qid=%s AND lang=%s", (qid, lang))
        old = {pos: (h, s) for pos, h, s in c.fetchall()}
        new = {i: (p["hash"], p["section"][:255]) for i, p in enumerate(paras)}
        gone = [pos for pos in old if pos not in new]
        changed = [(qid, lang, pos, s, h) for pos, (h, s) in new.items() if old.get(pos) != (h, s)]
        if gone:
            c.execute(f"DELETE FROM xl_page_para WHERE qid=%s AND lang=%s AND pos IN ({ph(len(gone))})", (qid, lang, *gone))
        if changed:
            c.executemany("REPLACE INTO xl_page_para(qid, lang, pos, section, hash) VALUES (%s,%s,%s,%s,%s)", changed)
        c.execute("""INSERT INTO xl_page(qid, lang, title, rev_id, notes) VALUES (%s,%s,%s,%s,%s)
                     ON DUPLICATE KEY UPDATE title=VALUES(title), rev_id=VALUES(rev_id), notes=VALUES(notes)""",
                  (qid, lang, title, rev, json.dumps(notes)))
        return len(changed)
    out = await run(f)
    bump()
    return out


async def verdicts(keys):
    if not keys: return {}

    def f(c):
        c.execute(f"SELECT cluster_key, result FROM xl_verdict WHERE cluster_key IN ({ph(len(keys))})", list(keys))
        return {k: json.loads(r) for k, r in c.fetchall()}
    return await run(f)


async def put_verdict(key, model, result, in_tok, out_tok, ms):
    await run(lambda c: c.execute(
        "REPLACE INTO xl_verdict(cluster_key, model, result, in_tok, out_tok, ms) VALUES (%s,%s,%s,%s,%s,%s)",
        (key, model, json.dumps(result, ensure_ascii=False), in_tok, out_tok, ms)))
    bump()


async def sync_findings(qid, pivot, findings, complete):
    """Insert new findings; when the analysis covered every cluster (`complete`), delete the ones that are gone, so
    system versioning records them as resolved."""
    def f(c):
        c.execute("SELECT id FROM xl_finding WHERE qid=%s AND pivot=%s", (qid, pivot))
        old = {r[0] for r in c.fetchall()}
        cur = {x["id"] for x in findings}
        add = [x for x in findings if x["id"] not in old]
        if add:
            c.executemany("""INSERT IGNORE INTO xl_finding(id, qid, pivot, kind, langs, what, payload, cluster_key)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                          [(x["id"], qid, pivot, x["kind"], ",".join(x["langs"])[:64], x["what"][:500],
                            json.dumps(x, ensure_ascii=False), x["cluster_key"]) for x in add])
        gone = list(old - cur) if complete else []
        if gone:
            c.execute(f"DELETE FROM xl_finding WHERE id IN ({ph(len(gone))})", gone)
        return len(add), len(gone)
    out = await run(f)
    bump()
    return out


async def finding(fid):
    def f(c):
        c.execute("SELECT payload, qid, pivot FROM xl_finding WHERE id=%s", (fid,))
        r = c.fetchone()
        return (json.loads(r[0]), r[1], r[2]) if r else (None, None, None)
    return await run(f)


async def history(qid):
    def f(c):
        c.execute("""SELECT id, pivot, kind, langs, what, ROW_START, ROW_END FROM xl_finding FOR SYSTEM_TIME ALL
                     WHERE qid=%s ORDER BY ROW_START DESC LIMIT 300""", (qid,))
        out = []
        for i, pv, k, l, w, s, e in c.fetchall():
            open_ = e.year >= 2038
            out.append({"id": i, "pivot": pv, "kind": k, "langs": l.split(","), "what": w, "first_seen": s.isoformat(),
                        "resolved": None if open_ else e.isoformat()})
        c.execute("""SELECT lang, rev_id, ROW_START FROM xl_page FOR SYSTEM_TIME ALL WHERE qid=%s
                     ORDER BY ROW_START DESC LIMIT 100""", (qid,))
        revs = [{"lang": l, "rev": r, "seen": s.isoformat()} for l, r, s in c.fetchall()]
        return {"findings": out, "revisions": revs}
    return await run(f)


async def source_check(fid):
    def f(c):
        c.execute("SELECT result FROM xl_source_check WHERE finding_id=%s", (fid,))
        r = c.fetchone()
        return json.loads(r[0]) if r else None
    return await run(f)


async def put_source_check(fid, result):
    await run(lambda c: c.execute("REPLACE INTO xl_source_check(finding_id, result) VALUES (%s,%s)",
                                  (fid, json.dumps(result, ensure_ascii=False))))


async def similar(hash_, k=8, exclude_qid=None, qvec=None):
    """Paragraphs in any cached article and language closest to this one (MariaDB vector index).
    qvec: search with this vector (the claim's own sentence) instead of the whole paragraph's."""
    def f(c):
        if qvec is not None: emb = qvec.astype(np.float32).tobytes()
        else:
            c.execute("SELECT emb FROM xl_para WHERE hash=%s", (hash_,))
            r = c.fetchone()
            if not r: return []
            emb = r[0]
        c.execute("SET SESSION mhnsw_ef_search = 200")
        c.execute("""SELECT p.hash, p.lang, p.text, VEC_DISTANCE_COSINE(p.emb, %s) AS d FROM xl_para p
                     WHERE p.hash <> %s ORDER BY d LIMIT %s""", (emb, hash_, k * 3))
        hits = c.fetchall()
        if not hits: return []
        hs = [h for h, *_ in hits]
        c.execute(f"""SELECT pp.hash, pg.qid, pg.lang, pg.title, pp.section FROM xl_page_para pp
                      JOIN xl_page pg ON pg.qid = pp.qid AND pg.lang = pp.lang WHERE pp.hash IN ({ph(len(hs))})""", hs)
        where = {}
        for h, q, l, t, s in c.fetchall(): where.setdefault(h, (q, l, t, s))
        out = []
        for h, lang, text, d in hits:
            if h not in where or where[h][0] == exclude_qid: continue
            q, l, t, s = where[h]
            out.append({"hash": h, "qid": q, "lang": l, "title": t, "section": s, "text": text[:400],
                        "similarity": round(1 - float(d), 3)})
            if len(out) >= k: break
        return out
    return await run(f)


async def similar_cached(key):
    """Stored result, valid while xl_para has as many paragraphs as when it was computed."""
    def f(c):
        c.execute("""SELECT s.hits, s.n_para = (SELECT COUNT(*) FROM xl_para) FROM xl_similar s WHERE s.k=%s""", (key,))
        r = c.fetchone()
        return json.loads(r[0]) if r and r[1] else None
    return await run(f)


async def put_similar(key, hits):
    await run(lambda c: c.execute("""REPLACE INTO xl_similar(k, n_para, hits)
                                     SELECT %s, COUNT(*), %s FROM xl_para""", (key, json.dumps(hits, ensure_ascii=False))))


async def stats():
    def f(c):
        out = {}
        for t in ("xl_para", "xl_page", "xl_verdict", "xl_finding", "xl_source_check"):
            c.execute(f"SELECT COUNT(*) FROM {t}"); out[t] = c.fetchone()[0]
        c.execute("SELECT VERSION()"); out["version"] = c.fetchone()[0]
        return out
    return await run(f)
