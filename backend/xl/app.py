"""HTTP API: server-sent events for the live comparison and the source check, JSON for the rest."""
import hashlib, json, os, re

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse

from . import atlas, db, pipeline, sources
from .config import CONTACT, EXTRA_DEFAULT, EXTRA_MAX, LANGS_DEFAULT

app = FastAPI(title="xlang lens")
app.add_middleware(CORSMiddleware, allow_origin_regex=r"^(https://[a-z-]+(\.m)?\.wikipedia\.org|chrome-extension://.*|http://localhost(:\d+)?)$",
                   allow_methods=["GET", "POST"], allow_headers=["*"])

app.add_middleware(GZipMiddleware, minimum_size=2000)

_LANG = re.compile(r"^[a-z-]{2,12}$")


def sse(gen):
    async def stream():
        try:
            async for kind, data in gen:
                yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
        except Exception as e:  # report instead of cutting the stream silently
            import traceback; traceback.print_exc()
            yield f"event: error\ndata: {json.dumps({'message': f'{type(e).__name__}: {e}'[:300]})}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/check")
async def check(lang: str, title: str = "", qid: str = "", langs: str = ",".join(LANGS_DEFAULT), analyze: str = "cached",
                extra: int = EXTRA_DEFAULT):
    ls = [l for l in langs.split(",") if _LANG.match(l)][:8]
    if not _LANG.match(lang): return JSONResponse({"error": "bad lang"}, 400)
    if qid and not re.match(r"^Q\d+$", qid): qid = ""
    return sse(pipeline.check(lang, title or None, qid or None, ls, "all" if analyze == "all" else "cached",
                               max(0, min(extra, EXTRA_MAX))))


@app.post("/verify/{fid}")
async def verify(fid: str):
    return sse(sources.verify(fid))


_similar = {}   # key -> (db.GEN at the time, hits): no database call while nothing new was written


@app.get("/similar/{h}")
async def similar(h: str, qid: str = "", q: str = ""):
    """Nearest paragraphs in other articles. With q (the finding's quote) the search uses that sentence's vector.
    Cached in memory, then in xl_similar, so repeat clicks and pre-warmed demo findings return at once."""
    if not re.match(r"^[0-9a-f]{16}$", h): return JSONResponse({"error": "bad hash"}, 400)
    q = q.strip()[:600]
    key = hashlib.sha1(f"{h}|{qid}|{q}".encode()).hexdigest()
    m = _similar.get(key)
    if m and m[0] == db.GEN[0]: return {"hits": m[1], "cached": "memory"}
    hits = await db.similar_cached(key)
    src = "db"
    if hits is None:
        qvec = (await pipeline.embed([q]))[0][0] if q else None
        hits = await db.similar(h, exclude_qid=qid or None, qvec=qvec)
        await db.put_similar(key, hits)
        src = None
    _similar[key] = (db.GEN[0], hits)
    if len(_similar) > 5000: _similar.pop(next(iter(_similar)))
    return {"hits": hits, "cached": src}


@app.get("/history")
async def history(qid: str):
    if not re.match(r"^Q\d+$", qid): return JSONResponse({"error": "bad qid"}, 400)
    return await db.history(qid)


@app.get("/health")
async def health():
    from . import wiki
    return {"ok": True, "db": await db.stats(), "wikimedia": {**wiki.stats, "contact_in_user_agent": bool(CONTACT)}}


# ---------- atlas: the live view of the database (viz/index.html, served here so it can call the API)
_ATLAS_HTML = next((p for p in (os.environ.get("XL_ATLAS_HTML", ""), "/root/atlas.html",
                                os.path.join(os.path.dirname(__file__), "..", "..", "viz", "index.html")) if p and os.path.exists(p)), None)


@app.get("/atlas", response_class=HTMLResponse)
async def atlas_page():
    if not _ATLAS_HTML: return HTMLResponse("atlas page not deployed", 404)
    html = open(_ATLAS_HTML, encoding="utf-8").read()
    return HTMLResponse("<!doctype html><html lang=en><head><meta charset=utf-8>"
                        "<meta name=viewport content='width=device-width,initial-scale=1,viewport-fit=cover'>"
                        "<style>body{margin:0}[hidden]{display:none!important}</style>"
                        "<script>window.XL_LIVE=true</script>" + html.replace('<script src="data.js"></script>', ""),
                        headers={"Cache-Control": "no-cache"})


# ?v=<gen> is only a cache key for the demo site's edge cache; the X-Atlas-Gen header says which build was served
@app.get("/atlas/data.json")
async def atlas_data():
    gen, body = await atlas.document()
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-cache", "X-Atlas-Gen": str(gen)})


@app.get("/atlas/texts.json")
async def atlas_texts():
    gen, body = await atlas.texts()
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-cache", "X-Atlas-Gen": str(gen)})


@app.get("/atlas/version")
async def atlas_version():
    """No database access: the gateway counts its own writes."""
    return {"gen": db.GEN[0], "built": atlas._cache["gen"], "placing": atlas.placing}
