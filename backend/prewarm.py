"""Run the full comparison on the demo articles, so they open instantly in the extension. Also fills the caches for
"Same claim elsewhere" on every finding and, with --sources N, the source check on the first N findings per article.

  python prewarm.py [backend-url] [--sources N]     # or set XL_GATEWAY to the gateway URL
"""
import argparse, concurrent.futures as cf, json, os, time, urllib.parse, urllib.request

ARTICLES = [
    ("en", "Winter War"), ("fi", "Talvisota"), ("en", "Finnish Civil War"), ("fi", "Suomen sisällissota"),
    ("sv", "Finska inbördeskriget"), ("en", "Åland Islands"), ("sv", "Ålandsfrågan"), ("en", "Continuation War"),
    ("en", "Lapland War"), ("en", "Carl Gustaf Emil Mannerheim"), ("en", "Battle of Tali-Ihantala"),
    ("en", "Finland"), ("fi", "Jatkosota"),
]
# Themed batch (14 Nov): per theme the 10 candidates with the most language editions (Wikidata sitelinks), read in
# English and compared with a fixed set of editions (extra=0), so the extension shows them cached when its options
# list the same editions.
THEME_LANGS = {
    "economics": "en,ru,de,fr,zh,es",
    "society": "en,es,ar,ru,de,pl",
    "history": "en,de,fr,ru,tr,ar",
    "religion": "en,es,ar,fa,tr,ru",
}
THEMES = {
    "economics": ["Communism", "Anarchism", "Socialism", "Liberalism", "Capitalism", "Fascism", "Globalization",
                  "Marxism", "Conservatism", "Inflation"],
    "society": ["Human rights", "Feminism", "Slavery", "Homosexuality", "Abortion", "Racism", "Capital punishment",
                "Terrorism", "Poverty", "Prostitution"],
    "history": ["World War II", "World War I", "Ottoman Empire", "Cold War", "French Revolution", "The Holocaust",
                "Industrial Revolution", "Crusades", "Vietnam War", "Colonialism"],
    "religion": ["Jesus", "Bible", "Christianity", "Islam", "Religion", "Buddhism", "Muhammad", "God", "Quran",
                 "Atheism"],
}
SETS = {"demo": [(l, t, None, None) for l, t in ARTICLES],
        **{th: [("en", t, THEME_LANGS[th], 0) for t in ts] for th, ts in THEMES.items()}}
SETS["themes"] = [x for th in THEMES for x in SETS[th]]
URL = os.environ.get("XL_GATEWAY", "")  # the Modal gateway, called directly (the website proxy is rate limited)


def sse(req, timeout=600):
    """Yield (event, data) from a server-sent event stream."""
    with urllib.request.urlopen(req, timeout=timeout) as r:
        kind = None
        for line in r:
            line = line.decode().strip()
            if line.startswith("event: "): kind = line[7:]
            elif line.startswith("data: "): yield kind, json.loads(line[6:])


def run(lang, title, langs=None, extra=None):
    p = {"lang": lang, "title": title, "analyze": "all"}
    if langs: p["langs"] = langs
    if extra is not None: p["extra"] = extra
    q = urllib.parse.urlencode(p)
    t = time.time()
    done, qid, findings = {}, "", []
    for kind, data in sse(f"{URL}/check?{q}"):
        if kind == "meta": qid = data.get("qid", "")
        elif kind == "finding": findings.append(data)
        elif kind in ("done", "error"): done = {kind: data}
    d = done.get("done", {})
    line = (f"{lang}:{title}: {time.time() - t:.0f} s, {d.get('facts', '?')} facts, {d.get('framing', '?')} framing, "
            f"${d.get('llm', {}).get('usd', 0)}" + (f" ERROR {done['error']}" if "error" in done else ""))
    return line, lang, qid, findings


def similar(lang, qid, f):
    pos = next((p for p in f["positions"] if p["lang"] == lang), f["positions"][0])
    q = urllib.parse.urlencode({"qid": qid, "q": pos.get("quote") or ""})
    with urllib.request.urlopen(f"{URL}/similar/{pos['hash']}?{q}", timeout=120) as r:
        return json.loads(r.read()).get("cached")


def verify(fid):
    for kind, data in sse(urllib.request.Request(f"{URL}/verify/{fid}", method="POST", data=b""), timeout=300):
        if kind == "verdict": return "cached" if data.get("cached") else "new"
        if kind == "error": return "error"
    return "none"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", default=URL)
    ap.add_argument("--set", default="demo", choices=list(SETS),
                    help="demo (Finnish wars, default), themes (all 40) or one theme")
    ap.add_argument("--sources", type=int, default=0, help="source-check the first N findings of each article")
    a = ap.parse_args()
    if not a.url: ap.error("pass the gateway URL or set XL_GATEWAY")
    URL = a.url.rstrip("/")
    with cf.ThreadPoolExecutor(2) as ex:
        results = list(ex.map(lambda x: run(*x), SETS[a.set]))
    for line, lang, qid, findings in results:
        t = time.time()
        with cf.ThreadPoolExecutor(4) as ex:
            sim = list(ex.map(lambda f: similar(lang, qid, f), findings))
        src = [verify(f["id"]) for f in findings[:a.sources]]  # one at a time: web search rate-limits bursts
        print(f"{line} | similar: {len(sim)} ({sum(1 for s in sim if s)} already cached)"
              + (f" | sources: {src.count('cached')} cached, {src.count('new')} new, {src.count('error')} failed" if src else "")
              + f" | {time.time() - t:.0f} s", flush=True)
