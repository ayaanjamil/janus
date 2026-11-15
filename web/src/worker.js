// xlang lens demo: real Wikipedia pages, proxied on our domain, with the extension's scripts injected.
//   /{lang}/wiki/{title}   article (HTML rewritten so links stay in the demo; skin assets load from Wikipedia)
//   /{lang}/w/index.php    search / special pages, same treatment; other /{lang}/w/* passes through (api, rest, load)
//   /w/*, /wiki/*          paths MediaWiki's own JS builds; the language comes from the Referer
//   /api/*                 the xlang backend on Modal (SSE streams through untouched)
//   /go?lang=&q=           landing-page search
// Static files (/, /demo.css, /ext/*) are served from ./public before this Worker runs.

const UA = "xlang-lens-demo/0.1 (MariaDB x Wikipedia hackathon demo; read-only page proxy)";
const LANG = /^[a-z][a-z0-9-]{1,15}$/;
const EDITIONS = [["en", "English"], ["fi", "Suomi"], ["sv", "Svenska"], ["de", "Deutsch"],
  ["fr", "Français"], ["ru", "Русский"], ["es", "Español"], ["uk", "Українська"]];
const WIKI_ABS =/^(?:https?:)?\/\/([a-z][a-z0-9-]*)\.wikipedia\.org(\/wiki\/.*)$/;

export default {
  async fetch(req, env, ctx) {
    const url = new URL(req.url);
    const p = url.pathname;

    if (p.startsWith("/api/")) return api(req, url, env, ctx);
    if (p === "/go") {
      const lang = LANG.test(url.searchParams.get("lang") || "") ? url.searchParams.get("lang") : "en";
      const q = (url.searchParams.get("q") || "").trim();
      return redirect(q ? `/${lang}/w/index.php?search=${encodeURIComponent(q)}&go=Go` : `/${lang}/wiki/`);
    }

    // paths built by MediaWiki JS without our language prefix
    if (p.startsWith("/wiki/") || p.startsWith("/w/")) {
      const lang = refLang(req) || "en";
      // pages (articles, search, specials) go through the rewriting proxy; api/rest/load.php pass through
      if (p.startsWith("/wiki/") || p === "/w/index.php") return redirect(`/${lang}${p}${url.search}`);
      return passthrough(req, `https://${lang}.wikipedia.org${p}${url.search}`);
    }

    const m = p.match(/^\/([^/]+)(\/.*)?$/);
    if (!m || !LANG.test(m[1])) return new Response("Not found", { status: 404 });
    const lang = m[1], rest = m[2] || "/";
    if (rest === "/" || rest === "/wiki") return redirect(`/${lang}/wiki/`);
    if (rest.startsWith("/wiki/") || rest === "/w/index.php") return page(req, lang, rest + url.search);
    if (rest.startsWith("/w/")) return passthrough(req, `https://${lang}.wikipedia.org${rest}${url.search}`);
    return new Response("Not found", { status: 404 });
  },
};

function redirect(to, status = 302) {
  return new Response(null, { status, headers: { Location: to } });
}

function refLang(req) {
  try {
    const r = new URL(req.headers.get("Referer") || "");
    const l = r.pathname.split("/")[1];
    return LANG.test(l) ? l : null;
  } catch { return null; }
}

// Wikipedia URL (absolute or /wiki/ relative) -> our path; anything else unchanged
function local(href, lang) {
  const m = href.match(WIKI_ABS);
  if (m) return `/${m[1]}${m[2]}`;
  if (href.startsWith("/wiki/")) return `/${lang}${href}`;
  return href;
}

async function api(req, url, env, ctx) {
  if (!["GET", "POST", "HEAD", "OPTIONS"].includes(req.method)) return new Response("Method not allowed", { status: 405 });
  const ip = req.headers.get("CF-Connecting-IP") || "local";
  const costly = url.pathname.startsWith("/api/verify/") ||
    (url.pathname === "/api/check" && url.searchParams.get("analyze") === "all");
  for (const rl of costly ? [env.RL_MODEL, env.RL_API] : [env.RL_API]) {
    if (rl && !(await rl.limit({ key: ip })).success)
      return Response.json({ message: costly
        ? "You've hit the demo limit for comparisons. Give it a minute and try again."
        : "Too many requests. Try again in a minute." }, { status: 429, headers: { "Retry-After": "60" } });
  }
  const target = env.BACKEND.replace(/\/$/, "") + url.pathname.slice(4) + url.search;

  // the atlas asks for the version first; a few seconds of staleness only delays a refresh
  if (req.method === "GET" && url.pathname === "/api/atlas/version") {
    const r = await fetch(target, { cf: { cacheTtl: 5, cacheEverything: true } });
    return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/json", "Cache-Control": "no-cache" } });
  }

  // atlas data: one build per database generation, so ?v=<gen> responses are cached at the edge (skips the slow
  // Modal round trip for every visitor after the first). Only stored when the backend says it served that same gen.
  const v = url.searchParams.get("v");
  if (req.method === "GET" && /^\/api\/atlas\/(data|texts)\.json$/.test(url.pathname) && /^\d{1,20}$/.test(v || "")) {
    const key = new Request(url.origin + url.pathname + "?v=" + v);
    const hit = await caches.default.match(key);
    if (hit) return hit;
    const r = await fetch(target, { headers: { Accept: "application/json" } });
    if (!r.ok) return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/json" } });
    const h = new Headers({ "Content-Type": "application/json", "X-Atlas-Gen": r.headers.get("X-Atlas-Gen") || "" });
    if (h.get("X-Atlas-Gen") !== v) { h.set("Cache-Control", "no-cache"); return new Response(r.body, { headers: h }); }
    h.set("Cache-Control", "public, max-age=86400");
    const res = new Response(r.body, { headers: h });
    ctx.waitUntil(caches.default.put(key, res.clone()));
    return res;
  }
  const r = await fetch(target, {
    method: req.method,
    headers: { Accept: req.headers.get("Accept") || "*/*", "Content-Type": req.headers.get("Content-Type") || "" },
    body: req.method === "POST" ? req.body : undefined,
  });
  const h = new Headers(r.headers);
  h.delete("set-cookie");
  if ((h.get("content-type") || "").includes("event-stream")) h.set("Cache-Control", "no-cache, no-transform");
  return new Response(r.body, { status: r.status, headers: h });
}

async function passthrough(req, target) {
  if (req.method !== "GET" && req.method !== "HEAD") return new Response("Read-only", { status: 405 });
  const r = await fetch(target, { headers: { "User-Agent": UA, Accept: req.headers.get("Accept") || "*/*" }, cf: { cacheTtl: 300 } });
  const h = new Headers();
  for (const k of ["content-type", "cache-control", "expires", "last-modified", "etag"]) if (r.headers.get(k)) h.set(k, r.headers.get(k));
  return new Response(r.body, { status: r.status, headers: h });
}

async function page(req, lang, path) {
  if (req.method !== "GET" && req.method !== "HEAD") return new Response("Read-only", { status: 405 });
  const origin = `https://${lang}.wikipedia.org`;
  const r = await fetch(origin + path, {
    redirect: "manual",
    headers: { "User-Agent": UA, "Accept-Language": lang },
    cf: { cacheTtl: 600, cacheEverything: true },
  });

  if (r.status >= 300 && r.status < 400) {
    const loc = r.headers.get("Location") || "";
    let to = loc;
    try {
      const u = new URL(loc, origin);
      to = u.hostname.endsWith(".wikipedia.org") ? local(u.href, lang) : u.href;
      if (to === u.href && u.hostname === `${lang}.wikipedia.org` && u.pathname === "/w/index.php") to = `/${lang}/w/index.php${u.search}`;
    } catch { /* keep */ }
    return redirect(to, r.status === 301 ? 302 : r.status);
  }
  if (!(r.headers.get("content-type") || "").includes("text/html")) return passthrough(req, origin + path);

  const abs = (v) => (v && (v.startsWith("/w/") || v.startsWith("/static/")) ? origin + v : v);
  const absAttr = (attr) => ({ element(el) { const v = el.getAttribute(attr); if (v) el.setAttribute(attr, abs(v)); } });
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  const out = new HTMLRewriter()
    .on("a[href]", {
      element(el) {
        const v = el.getAttribute("href");
        const l = local(v, lang);
        if (l !== v) { el.setAttribute("href", l); return; }
        if (v.startsWith("/w/")) { el.setAttribute("href", origin + v); el.setAttribute("target", "_blank"); }  // edit, history: real Wikipedia
      },
    })
    .on("form[action]", {
      element(el) {
        const v = el.getAttribute("action");
        if (v === "/w/index.php") el.setAttribute("action", `/${lang}/w/index.php`);
      },
    })
    .on("link[href]", absAttr("href"))
    .on("script[src]", absAttr("src"))
    .on("img[src]", absAttr("src"))
    .on("img[srcset]", {
      element(el) {
        el.setAttribute("srcset", el.getAttribute("srcset").split(",").map((s) => abs(s.trim())).join(", "));
      },
    })
    // Vector's desktop page pins the viewport at 1120px, so phones render it zoomed out; its CSS is responsive anyway
    .on('meta[name="viewport"]', { element(el) { el.setAttribute("content", "width=device-width, initial-scale=1"); } })
    .on("title", { text(t) { if (t.lastInTextNode) t.after(" · Janus", { html: false }); } })
    .on("head", {
      element(el) {
        el.append(`<script>globalThis.xlDemo={lang:"${esc(lang)}"}</script>
<link rel="stylesheet" href="/ext/page.css"><link rel="stylesheet" href="/demo.css">
<link rel="icon" href="/janus.svg" type="image/svg+xml">`, { html: true });
      },
    })
    // the Wikipedia logo keeps going to Main_Page; this chip beside it goes back to the Janus home page
    .on(".vector-header-start", {
      element(el) {
        el.append(`<a id="xl-home" href="/" title="Back to the Janus home page"><img src="/janus.svg" alt=""><span>Janus</span></a>`, { html: true });
        // pages without Wikipedia's own language button (search, special pages) get this one; demo.css hides it otherwise
        el.append(`<select id="xl-lang" aria-label="Language edition" title="Switch language edition" onchange="xlSwitch(this.value)">${
          EDITIONS.map(([c, n]) => `<option value="${c}"${c === lang ? " selected" : ""}>${n}</option>`).join("")
        }${EDITIONS.some(([c]) => c === lang) ? "" : `<option value="${esc(lang)}" selected>${esc(lang)}</option>`}</select>
<script>function xlSwitch(to){var q=new URLSearchParams(location.search).get("search");
location.href=q?"/"+to+"/w/index.php?search="+encodeURIComponent(q)+"&fulltext=1":"/"+to+"/wiki/"}</script>`, { html: true });
      },
    })
    .on("body", {
      element(el) {
        // shim first (defines chrome.*), bridge last so content.js is listening when it posts mw.config
        el.append(`<script src="/ext/shim.js"></script><script src="/ext/wp-link.js"></script>
<script src="/ext/content.js"></script><script src="/ext/bridge.js"></script>`, { html: true });
      },
    })
    .transform(r);

  const h = new Headers({ "Content-Type": "text/html; charset=utf-8", "Cache-Control": "public, max-age=60" });
  return new Response(out.body, { status: r.status, headers: h });
}
