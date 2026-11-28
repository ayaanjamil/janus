# Janus

Wikipedia says different things in different languages. Janus shows you where, right on the page, and checks the cited
sources to see which edition has it right. Built on MariaDB.

You can try it without installing anything: https://janus.ayaanjamil.com serves real Wikipedia with Janus built in.
Good pages to start with are [Winter War](https://janus.ayaanjamil.com/en/wiki/Winter_War),
[Finnish Civil War](https://janus.ayaanjamil.com/en/wiki/Finnish_Civil_War) and
[Åland Islands](https://janus.ayaanjamil.com/en/wiki/Åland_Islands). The site also has
[Atlas](https://janus.ayaanjamil.com/atlas/), a live view of the database, and
[Priority](https://janus.ayaanjamil.com/priority/), a list of Finnish articles that need corrections.

## Install the extension
The extension works in Chrome and other Chromium browsers (Edge, Brave, Arc). It uses the hosted backend, so you don't
need to set anything up.

1. Download this repo: **Code → Download ZIP** at the top of this page, then unzip it. You can also
   `git clone https://github.com/ayaanjamil/janus`.
2. Open `chrome://extensions` and turn on **Developer mode** (top right).
3. Click **Load unpacked** and pick the `extension` folder inside the download.
4. Pin Janus from the puzzle-piece menu so its button stays in the toolbar.
5. Open a Wikipedia article, for example [Winter War](https://en.wikipedia.org/wiki/Winter_War). Janus starts
   comparing on its own. The badge on the toolbar button shows how many discrepancies it found, and clicking the button
   opens the panel.

The first comparison of an article takes up to about 20 seconds. After that it comes from MariaDB and takes under a
second. Under **Options** (right-click the toolbar button) you can pick which language editions are always compared,
how many extra editions to add, and whether checks start automatically.

## What it does
Open a Wikipedia article and Janus reads the other language editions alongside it (always en/fi/sv, plus the 3 editions
with the most references). It lines up the matching paragraphs and puts a dot beside every paragraph where the editions
differ. A dot is one of three kinds:
- Fact conflict: the editions give different numbers, dates or names.
- Framing: one edition describes the same event in loaded or one-sided wording.
- Coverage: some editions mention something the others leave out.

**Check sources** reads the references each edition cites, searches the web too, and quotes what the sources say.

Janus doesn't edit anything. Each finding opens the real Wikipedia passage with the text highlighted, and the editor
decides what to do there.

## How MariaDB is used
Janus runs on MariaDB Cloud serverless ([`backend/schema.sql`](backend/schema.sql)).
- Every paragraph is stored once, keyed by content hash, as a `VECTOR(1024)` (bge-m3) with an HNSW index (`xl_para`).
  Matching a claim across languages is one query, and so is finding the same claim in any other paragraph anyone has
  compared.
- Pages, paragraphs and findings (`xl_page`, `xl_page_para`, `xl_finding`) are `WITH SYSTEM VERSIONING`, so
  `FOR SYSTEM_TIME ALL` shows when a disagreement appeared and when an editor fixed it.
- Verdicts, source checks and language links (`xl_verdict`, `xl_source_check`, `xl_sitelinks`) are cached by content
  hash. An article that hasn't changed costs no model or embedding calls, and a repeat visit takes about 0.3 s.
- Atlas draws every paragraph vector on a 2D map (`xl_para_map`), along with a graph of which editions disagree and an
  `AS OF` time slider over the findings. New paragraphs are placed on the map with an HNSW nearest-neighbour search.

## How it works
```
extension / website --SSE--> FastAPI gateway on Modal (backend/xl)
   1 Wikidata sitelinks -> rank the other editions by references -> fetch the latest revision of each, in parallel
   2 editions MariaDB already has: read paragraphs + vectors from MariaDB
   3 the rest: Parsoid HTML -> paragraphs + reference URLs -> hash; embed only new hashes (bge-m3 on a Modal GPU)
   4 align each edition to the one being read (cosine >= 0.62) -> coverage + passage groups
   5 rank groups (differing numbers first) -> cached verdicts from MariaDB, else Gemini 3.8 Flash (one call per group)
   6 quote guard: a finding is shown only if its quotes appear word for word in the paragraphs
   7 sync findings into a system-versioned table (opened / resolved history)
```
On Winter War (6 editions, 696 paragraphs) the first finding shows up after 5 s and the whole comparison finishes in
about 21 s, for roughly $0.05.

## Repository
| Folder | What |
|---|---|
| [`web/`](web) | The website: a Cloudflare Worker that serves real Wikipedia pages with Janus injected (`/{lang}/wiki/{title}`), plus the landing page, Atlas and Priority. `/api/*` proxies the backend with per-visitor rate limits. |
| [`backend/`](backend) | The gateway (`xl/`: pipeline, MariaDB access, Wikipedia client, prompts, source check, atlas), the Modal apps and the schema. |
| [`extension/`](extension) | The Chrome extension. The website reuses its scripts, with `shim.js` standing in for `chrome.*`. |
| [`viz/`](viz) | The Atlas page. The gateway serves it at `/atlas` and it's built into the website. |

The project started out as "xlang lens", which is why the Python package is `xl`, the tables are `xl_*` and the Modal
apps are `xlang-*`.

## Run it yourself
Extension: see [Install the extension](#install-the-extension). To use your own backend instead of the hosted one,
set **Backend URL** under Options.

Website (needs Node, plus a Cloudflare account to deploy):
```
cd web && npm install
echo 'BACKEND=https://<you>--xlang.<region>.modal.run' > .dev.vars   # the gateway the /api proxy forwards to
npm run dev      # http://localhost:8787
npx wrangler secret put BACKEND   # once, before the first deploy
npm run deploy   # change the custom domain in wrangler.toml first
```

Backend (needs a MariaDB Cloud database, a Modal account and a Google AI Studio key):
```
cd backend
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env.local                  # fill in the MariaDB connection and GEMINI_API_KEY
python check_cloud.py --apply --secret      # test the connection, apply schema.sql, create the Modal secret xlang-mariadb
modal secret create xlang-gemini GEMINI_API_KEY=...
modal secret create xlang-verda VERDA_API_KEY=unused   # only used with XL_PROVIDER=kimi, but the app expects it
modal deploy embed_app.py                   # bge-m3 embedder
modal deploy modal_app.py                   # gateway at https://<you>--xlang.<region>.modal.run
uvicorn xl.app:app --port 8787              # or run the gateway locally
```
There are a few optional extras. `prewarm.py` compares the demo articles ahead of time (pass the gateway URL or set `XL_GATEWAY`), `layout_app.py` redraws the
Atlas map with UMAP, and `themes.py` tags articles by theme. Add an `xlang-exa` secret (`EXA_API_KEY`) and the source
check will search with Exa.

Every Wikipedia and Wikidata request goes through one rate limiter in `xl/wiki.py` (3 at a time, 150/min) and
identifies the client with `XL_CONTACT`, as Wikimedia asks.

## Licence
Code: MIT. Wikipedia content shown by the website is CC BY-SA 4.0.
