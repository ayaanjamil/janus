// Demo site only (web/): stands in for the extension runtime so content.js runs unchanged on a proxied
// Wikipedia page. chrome.runtime/storage map onto fetch + localStorage; a floating pill replaces the toolbar button.
(() => {
  const LANG = globalThis.xlDemo.lang;
  const KEY = "xl-demo-settings";
  const listeners = [];
  const emit = (m) => listeners.forEach((f) => { try { f(m); } catch (e) { console.error(e); } });

  // ---------- keep navigation inside the demo ----------
  // /wiki/X (relative, built by MediaWiki JS) and https://xx.wikipedia.org/wiki/X both map to /xx/wiki/X.
  function fix(href) {
    if (!href) return href;
    let u;
    try { u = new URL(href, location.href); } catch { return href; }
    const m = u.hostname.match(/^([a-z][a-z0-9-]*)\.wikipedia\.org$/);
    if (m && u.pathname.startsWith("/wiki/")) return `/${m[1]}${u.pathname}${u.search}${u.hash}`;
    if (m && u.pathname === "/w/index.php") return `/${m[1]}${u.pathname}${u.search}${u.hash}`;
    if (u.origin === location.origin && (u.pathname.startsWith("/wiki/") || u.pathname === "/w/index.php"))
      return `/${LANG}${u.pathname}${u.search}${u.hash}`;
    return href;
  }
  document.addEventListener("click", (e) => {
    const a = e.target.closest?.("a[href]");
    if (!a) return;
    const f = fix(a.getAttribute("href"));
    if (f !== a.getAttribute("href")) a.setAttribute("href", f);
  }, true);
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (f?.tagName !== "FORM") return;
    const a = f.getAttribute("action") || "";
    const fixed = fix(a);
    if (fixed !== a) f.setAttribute("action", fixed);
  }, true);
  for (const k of ["pushState", "replaceState"]) {
    const orig = history[k].bind(history);
    history[k] = (s, t, url) => orig(s, t, url == null ? url : fix(String(url)));
  }

  // ---------- settings ----------
  function load() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } }
  function save(v) { try { localStorage.setItem(KEY, JSON.stringify(v)); } catch { /* private mode */ } }

  // ---------- chrome.* ----------
  async function json(url) {
    try { const r = await fetch(url); return { ok: r.ok, data: await r.json() }; }
    catch (e) { return { ok: false, error: String(e) }; }
  }

  function connect() {
    const handlers = [], ctrl = new AbortController();
    const send = (m) => handlers.forEach((h) => h(m));
    return {
      onMessage: { addListener: (h) => handlers.push(h) },
      disconnect: () => ctrl.abort(),
      async postMessage(msg) {   // same SSE parsing as background.js
        try {
          const r = await fetch(msg.url, { method: msg.method || "GET", signal: ctrl.signal, headers: { Accept: "text/event-stream" } });
          if (r.status === 429) {   // demo rate limit: show its own message
            const m = (await r.json().catch(() => ({}))).message || "You've hit the demo limit. Give it a minute and try again.";
            send({ kind: "error", data: { message: m } }); return;
          }
          if (!r.ok) throw new Error(`backend answered ${r.status}`);
          const reader = r.body.getReader(), dec = new TextDecoder();
          let buf = "";
          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            buf += dec.decode(value, { stream: true });
            let i;
            while ((i = buf.indexOf("\n\n")) >= 0) {
              const block = buf.slice(0, i); buf = buf.slice(i + 2);
              let kind = "message", data = "";
              for (const line of block.split("\n")) {
                if (line.startsWith("event: ")) kind = line.slice(7);
                else if (line.startsWith("data: ")) data += line.slice(6);
              }
              try { send({ kind, data: JSON.parse(data) }); } catch { /* ignore malformed */ }
            }
          }
          send({ kind: "end" });
        } catch (e) {
          if (!ctrl.signal.aborted) send({ kind: "error", data: { message: "Cannot reach the Janus backend: " + e.message } });
        }
      },
    };
  }

  let firstBadge = true;
  window.chrome = {
    runtime: {
      getURL: (f) => `/ext/${f}`,
      connect,
      onMessage: { addListener: (f) => listeners.push(f) },
      sendMessage(msg, cb) {
        if (msg.type === "xl-json") { json(msg.url).then((r) => cb?.(r)); return Promise.resolve(); }
        if (msg.type === "xl-badge") {
          badge(msg);
          if (firstBadge) { firstBadge = false; if (innerWidth >= 1000) setTimeout(() => emit({ type: "xl-toggle" }), 400); }
        }
        return Promise.resolve();
      },
    },
    storage: { sync: { get: async (d) => ({ ...d, ...load(), backend: location.origin + "/api" }) } },
  };

  // ---------- page pushed aside while the drawer is open (wide screens) ----------
  const attach = Element.prototype.attachShadow;
  Element.prototype.attachShadow = function (o) {
    const s = attach.call(this, o);
    if (this.id === "xlang-lens") {
      const sync = () => {
        const open = !!s.querySelector(".root.open");
        document.documentElement.classList.toggle("xl-open", open);
        pill.classList.toggle("open", open);
      };
      new MutationObserver(sync).observe(s, { subtree: true, childList: true, attributes: true, attributeFilter: ["class"] });
    }
    return s;
  };

  // ---------- the pill (toolbar button + settings) ----------
  const ALL = ["en", "fi", "sv", "de", "fr", "ru", "es", "it", "pl", "et", "uk", "ja"];
  const pill = document.createElement("div");
  pill.id = "xl-pill";
  pill.innerHTML = `
    <button class="go" type="button"><span class="dot"></span><b>Janus</b><span class="cnt"></span></button>
    <button class="gear" type="button" aria-label="Choose editions" aria-expanded="false">⚙</button>
    <form class="set" hidden>
      <div class="h">Always compare with</div>
      <div class="langs">${ALL.map((l) => `<label><input type="checkbox" value="${l}">${l}</label>`).join("")}</div>
      <label class="ex">+ <select name="extra">${[0, 1, 2, 3, 4, 5].map((n) => `<option>${n}</option>`).join("")}</select> of the most referenced other editions</label>
      <button type="submit">Apply</button>
    </form>`;
  const $ = (s) => pill.querySelector(s);
  $(".go").addEventListener("click", () => emit({ type: "xl-toggle" }));
  $(".gear").addEventListener("click", () => {
    const f = $(".set"), show = f.hidden;
    if (show) {
      const s = { langs: "en,fi,sv", extra: 3, ...load() };
      const on = s.langs.split(",");
      f.querySelectorAll("input").forEach((i) => (i.checked = on.includes(i.value)));
      f.extra.value = String(s.extra);
    }
    f.hidden = !show; $(".gear").setAttribute("aria-expanded", String(show));
  });
  $(".set").addEventListener("submit", (e) => {
    e.preventDefault();
    const langs = [...pill.querySelectorAll(".langs input:checked")].map((i) => i.value);
    save({ ...load(), langs: (langs.length ? langs : ["en"]).join(","), extra: Number(e.target.extra.value) });
    location.reload();
  });

  function badge(m) {
    const n = m.count || 0;
    $(".cnt").textContent = m.busy ? "comparing…" : n ? `${n} difference${n === 1 ? "" : "s"}` : "no differences yet";
    pill.dataset.state = m.busy ? "busy" : m.facts ? "facts" : n ? "framing" : "none";
  }

  const conf = globalThis.RLCONF || {};
  if (conf.wgNamespaceNumber != null && conf.wgNamespaceNumber !== 0 && !conf.wgIsMainPage) {
    pill.dataset.state = "idle";
    $(".cnt").textContent = "open an article to compare";
    $(".go").addEventListener("click", () => document.querySelector("#searchInput, .cdx-text-input__input")?.focus());
  }
  const mount = () => document.body.append(pill);
  if (document.body) mount(); else addEventListener("DOMContentLoaded", mount);
})();
