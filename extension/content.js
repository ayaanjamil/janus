// xlang lens: in-page drawer comparing this Wikipedia article with its other language editions.
// Suggestions only: every passage links to Wikipedia, where the editor decides (no accept/reject here).
//
// Rendering: the drawer shell is built once; streamed events update it in place (keyed cards, tweened numbers,
// transitioned meters), so only what is new animates. Updates are coalesced to one per animation frame.
(() => {
  const DEFAULTS = { backend: "https://janus.ayaanjamil.com/api", langs: "en,fi,sv", extra: 3, auto: true };
  const OLD_LANGS = "en,fi,sv,de,fr,ru";  // the previous default, kept in storage by anyone who pressed Save
  const NAMES = { en: "English", fi: "Finnish", sv: "Swedish", de: "German", fr: "French", ru: "Russian", uk: "Ukrainian",
    es: "Spanish", it: "Italian", pl: "Polish", et: "Estonian", nl: "Dutch", no: "Norwegian", da: "Danish", ja: "Japanese", zh: "Chinese" };
  const { wikipediaUrl } = globalThis.xlWpLink;
  const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;

  let cfg = DEFAULTS, page = null, port = null;
  const S = { editions: [], coverage: null, findings: new Map(), progress: null, done: null, error: null,
              busy: false, analyzing: false, tab: "facts", t0: 0, history: null, verdicts: {}, steps: {}, verr: {}, similar: {} };

  // ---------- DOM: drawer in a closed shadow root ----------
  const host = document.createElement("div");
  host.id = "xlang-lens";
  const shadow = host.attachShadow({ mode: "closed" });
  const link = document.createElement("link");
  link.rel = "stylesheet"; link.href = chrome.runtime.getURL("drawer.css");
  const root = document.createElement("div");
  root.className = "root"; root.setAttribute("role", "complementary"); root.setAttribute("aria-label", "Language editions compared");
  shadow.append(link, root);

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let displayNames = null;
  try { displayNames = new Intl.DisplayNames(["en"], { type: "language" }); } catch { /* codes only */ }
  const name = (l) => { if (NAMES[l]) return NAMES[l]; try { return displayNames?.of(l) || l; } catch { return l; } };
  const ofKind = (k) => [...S.findings.values()].filter((f) => f.kind === k);
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const translateUrl = (from, to, text) =>
    `https://translate.google.com/?sl=${from}&tl=${to}&text=${encodeURIComponent(text)}&op=translate`;
  const html = (s) => { const t = document.createElement("template"); t.innerHTML = s.trim(); return t.content.firstElementChild; };

  root.innerHTML = `
    <header>
      <div class="top">
        <h1>Other language editions</h1>
        <button class="x" data-act="close" aria-label="Close">×</button>
      </div>
      <div class="status" aria-live="polite"></div>
      <div class="bar idle"><i></i></div>
    </header>
    <div class="strip"></div>
    <div class="note"></div>
    <nav role="tablist">
      <button role="tab" data-tab="facts">Facts<span class="n"></span></button>
      <button role="tab" data-tab="framing">Framing<span class="n"></span></button>
      <button role="tab" data-tab="coverage">Coverage</button>
      <button role="tab" data-tab="history">History</button>
    </nav>
    <main><div class="list"></div><div class="state"></div></main>`;
  const $ = (sel) => root.querySelector(sel);
  const R = { status: $(".status"), bar: $(".bar"), barI: $(".bar i"), strip: $(".strip"), note: $(".note"),
              main: $("main"), list: $(".list"), state: $(".state"),
              nFacts: $('[data-tab="facts"] .n'), nFraming: $('[data-tab="framing"] .n') };

  function theme() {
    const c = document.documentElement.classList;
    root.classList.toggle("dark", c.contains("skin-theme-clientpref-night") ||
      (c.contains("skin-theme-clientpref-os") && matchMedia("(prefers-color-scheme: dark)").matches));
  }

  function ago(ts) {
    if (!ts) return "";
    const d = (Date.now() - Date.parse(ts)) / 864e5;
    return d < 1 ? "today" : d < 2 ? "yesterday" : d < 60 ? `${Math.round(d)} d ago` : `${Math.round(d / 30)} mo ago`;
  }

  // numbers that change count up/down instead of jumping (tabular figures, so nothing shifts)
  function tween(el, to, { suffix = "", dur = 520 } = {}) {
    const from = Number(el.dataset.v ?? 0);
    el.dataset.v = to;
    if (from === to && el.textContent) return;
    if (REDUCED || !el.isConnected) { el.textContent = to + suffix; return; }
    const t0 = performance.now();
    const step = (t) => {
      const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 4); // ease-out-quart
      el.textContent = Math.round(from + (to - from) * e) + suffix;
      if (k < 1 && el.dataset.v == to) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function tick(el) { // brief emphasis when a counter goes up
    el.classList.remove("tick"); void el.offsetWidth; el.classList.add("tick");
  }

  // ---------- update (coalesced per frame) ----------
  let frame = 0, batch = 0;
  function schedule() { if (!frame) frame = requestAnimationFrame(() => { frame = 0; batch = 0; update(); }); }

  function update() {
    theme();
    if (page?.main) { mainPage(); return; }
    updateHeader(); updateStrip(); updateTabs(); updateList(); updateState();
    const fc = ofKind("fact").length, nc = ofKind("framing").length;
    chrome.runtime.sendMessage({ type: "xl-badge", count: fc + nc, facts: fc, busy: S.busy && S.analyzing }).catch(() => {});
  }

  function updateHeader() {
    const secs = Math.round((performance.now() - S.t0) / 1000);
    const p = S.progress || {}, doneN = p.done_llm || 0, total = doneN + (p.running || 0);
    let st = "";
    if (S.error) st = esc(S.error);
    else if (S.busy && !S.editions.length) st = "Fetching editions…";
    else if (S.busy && S.analyzing) st = `Comparing · <b class="num">${doneN}</b> of ${total} · ${secs} s`;
    else if (S.busy) st = "Aligning…";
    if (R.status.innerHTML !== st) R.status.innerHTML = st;
    const pct = !S.busy ? 100 : !S.editions.length ? 12 : !S.analyzing ? 30 : 30 + 70 * (doneN / Math.max(1, total));
    R.barI.style.width = pct + "%";
    R.bar.classList.toggle("idle", !S.busy);
  }

  function updateStrip() {
    const cov = S.coverage?.editions || [];
    S.editions.forEach((e, idx) => {
      let row = R.strip.querySelector(`.ed[data-lang="${e.lang}"]`);
      const isP = e.lang === page.lang;
      if (!row) {
        row = html(`<div class="ed ${isP ? "pivot" : ""}" data-lang="${esc(e.lang)}" style="--i:${idx}">
          <span class="code" title="${esc(name(e.lang))}">${esc(e.lang)}</span>
          <span class="meter ${isP ? "" : "loading"}"><i></i></span>
          <span class="num"></span>
          <a class="t" href="${esc(wikipediaUrl(e.lang, e.title))}" target="_blank" rel="noopener"
            ${e.extra ? `title="${e.extra.refs >= 500 ? "500+" : e.extra.refs} external links, ${Math.round(e.extra.bytes / 1000)} kB"` : ""}>${e.title === page.title ? "" : esc(e.title) + " · "}edited ${esc(ago(e.touched))}</a></div>`);
        if (e.extra && !R.strip.querySelector(".sep")) R.strip.append(html(`<div class="sep" style="--i:${idx}"
          title="The other editions with the most external links (≈ references), then the longest: where the article gets the most attention">Most referenced elsewhere</div>`));
        R.strip.append(row);
        void row.querySelector(".meter i").offsetWidth;  // commit width 0 first, so the fill transitions
      }
      const meter = row.querySelector(".meter"), num = row.querySelector(".num");
      if (isP) {
        meter.querySelector("i").style.width = "100%";
        if (!num.textContent) num.textContent = `${e.paragraphs} ¶`;
        return;
      }
      const c = cov.find((x) => x.lang === e.lang);
      if (!c) { if (!num.textContent) num.textContent = `${e.paragraphs} ¶`; return; }
      if (meter.classList.contains("loading")) {
        meter.classList.remove("loading");
        num.innerHTML = `<span class="pc"></span> covered<span class="ownw"> · +<span class="own"></span> own</span>`;
        num.title = `Share of this article's paragraphs the ${name(e.lang)} edition also covers; + paragraphs only it has`;
      }
      const share = Math.round((100 * c.matched) / Math.max(1, c.pivot_paragraphs));
      meter.querySelector("i").style.width = share + "%";
      tween(num.querySelector(".pc"), share, { suffix: "%", dur: 700 });
      tween(num.querySelector(".own"), c.only_here, { dur: 700 });
      num.querySelector(".ownw").hidden = !c.only_here;
    });
    R.note.innerHTML = S.done?.note ? `<div class="err">${esc(S.done.note)}</div>` : "";
  }

  function updateTabs() {
    root.querySelectorAll("nav [data-tab]").forEach((b) => b.setAttribute("aria-selected", String(S.tab === b.dataset.tab)));
    for (const [el, k] of [[R.nFacts, "fact"], [R.nFraming, "framing"]]) {
      const n = ofKind(k).length, before = Number(el.dataset.v ?? 0);
      if (!S.findings.size && !S.done) { el.textContent = ""; continue; }
      tween(el, n, { dur: 360 });
      if (n > before) tick(el);
      el.classList.toggle("hot", k === "fact" && n > 0);
    }
  }

  // ---------- cards ----------
  let listTab = null, listVer = 0;
  const sortKey = (f) => (f.langs.includes(page.lang) ? 100 : 0) + f.positions.length;

  function updateList() {
    const tab = S.tab;
    if (tab === "coverage" || tab === "history") {
      const ver = tab === "coverage" ? (S.coverage ? 1 : 0) + (S.busy ? 0 : 2) : S.history ? 1 : 0;
      if (listTab !== tab || listVer !== ver) {
        R.list.innerHTML = tab === "coverage" ? coverageView() : historyView();
        listTab = tab; listVer = ver;
      }
      return;
    }
    const kind = tab === "facts" ? "fact" : "framing";
    const fresh = listTab !== tab;
    if (fresh) { R.list.innerHTML = ""; listTab = tab; R.main.scrollTo({ top: 0, behavior: "instant" }); }
    let items = ofKind(kind);
    if (fresh) items = items.sort((a, b) => sortKey(b) - sortKey(a));
    for (const f of items) {
      let card = R.list.querySelector(`.item[data-id="${f.id}"]`);
      if (!card) {
        card = html(kind === "fact" ? factView(f) : framingView(f));
        if (!fresh && !REDUCED) {           // new during streaming: staggered entrance; tab switches render still
          card.classList.add("enter");
          card.style.setProperty("--d", `${Math.min(batch++, 6) * 90}ms`);
          card.addEventListener("animationend", (e) => { if (e.target === card) card.classList.remove("enter"); });
        }
        R.list.append(card);
      }
      const dyn = card.querySelector(".dyn");
      if (dyn) {
        const key = dynKey(f);
        if (dyn.dataset.key !== key) { dyn.innerHTML = dynView(f); dyn.dataset.key = key; }
      }
    }
  }

  function updateState() {
    const tab = S.tab;
    let key = "", body = "";
    if (tab === "facts" || tab === "framing") {
      const n = ofKind(tab === "facts" ? "fact" : "framing").length;
      const p = S.progress || {}, pending = p.pending || 0, running = p.running || 0;
      if (S.busy && S.analyzing && running > 0) {
        key = "skel";
        body = `<div class="skel" aria-hidden="true"><i></i><i></i><i></i></div>
`;
      } else if (S.busy) {
        key = "busy";
      } else if (pending > 0) {
        key = "cta" + pending + (n ? "n" : "");
        body = `<div class="empty">${n ? `<p>${plural(pending, "passage group", "passage groups")} left to compare.</p>` : ""}
          <button class="cta" data-act="analyze">Compare editions</button><span class="cost">about 20 s</span></div>`;
      } else if (S.done && !n) {
        key = "none" + tab;
        body = `<div class="empty"><p>${tab === "facts" ? "No conflicting facts." : "No framing differences."}</p></div>`;
      }
    }
    if (R.state.dataset.key === key) return;
    R.state.dataset.key = key;
    R.state.innerHTML = body;
  }

  function rowView(p, f, odd, i) {
    const isP = p.lang === page.lang;
    return `<div class="row ${isP ? "pivot" : ""} ${odd ? "odd" : ""}" style="--i:${i + 2}">
      <span class="code" title="${esc(name(p.lang))}">${esc(p.lang)}</span>
      <div>${p.value ? `<span class="val">${esc(p.value)}</span> ` : ""}${p.claim ? `<span class="claim">${esc(p.claim)}</span>` : ""}
        <q lang="${esc(p.lang)}">“${esc(p.quote)}”</q>
        <div class="acts">${isP ? `<button data-act="show" data-id="${f.id}">Show in article</button>` : ""}
          <a href="${esc(wikipediaUrl(p.lang, p.title, p.quote))}" target="_blank" rel="noopener">Open ↗</a>
          ${isP ? "" : `<a href="${esc(translateUrl(p.lang, page.lang, p.quote))}" target="_blank" rel="noopener">Translate ↗</a>`}</div>
      </div></div>`;
  }

  function factView(f) {
    const norm = (v) => (v || "").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
    const counts = {};
    f.positions.forEach((p) => (counts[norm(p.value)] = (counts[norm(p.value)] || 0) + 1));
    const max = Math.max(...Object.values(counts));
    return `<article class="item fact" data-id="${f.id}">
      <h2 style="--i:1">${esc(f.what)}</h2>
      <div class="ledger">${f.positions.map((p, i) => rowView(p, f, max > 1 && counts[norm(p.value)] < max, i)).join("")}</div>
      <div class="dyn" style="--i:${f.positions.length + 2}"></div>
    </article>`;
  }

  function framingView(f) {
    return `<article class="item framing" data-id="${f.id}">
      <h2 style="--i:1">${esc(f.what)}</h2>
      <div class="ledger">${f.positions.map((p, i) => rowView(p, f, false, i)).join("")}</div>
      ${f.explanation ? `<p class="why" style="--i:${f.positions.length + 2}">${esc(f.explanation)}</p>` : ""}
      ${f.favours ? `<div class="favours" style="--i:${f.positions.length + 3}">Wording favours: ${esc(f.favours)}</div>` : ""}
    </article>`;
  }

  const inconclusive = (v) => ["unclear", "no sources", "unparsed"].includes(v?.verdict);
  const dynKey = (f) => [S.verdicts[f.id] ? "v" : "", S.steps[f.id] || "", S.verr[f.id] || "", S.similar[f.id] === "loading" ? "l" : S.similar[f.id] ? "s" : ""].join("|");

  function dynView(f) {
    const v = S.verdicts[f.id], st = S.steps[f.id], err = S.verr[f.id], sim = S.similar[f.id];
    // quiet text actions like the rest of the card; while one runs, its progress takes its place
    const busy = (text) => `<span class="busy"><span class="dot"></span>${esc(text)}</span>`;
    const check = st && !v ? busy(st) : v && !inconclusive(v) ? ""
      : `<button class="link" data-act="verify" data-id="${f.id}">${v ? "Check again" : "Check the sources"}</button>`;
    const same = sim === "loading" ? busy("Searching…") : sim ? ""
      : `<button class="link" data-act="similar" data-id="${f.id}">Same claim elsewhere</button>`;
    const acts = [check, same].filter(Boolean);
    return `${acts.length ? `<div class="foot">${acts.join('<span class="sep" aria-hidden="true">·</span>')}</div>` : ""}
      ${err && !st && !v ? `<p class="fail">${esc(err)}</p>` : ""}
      ${v ? verdictView(v) : ""}
      ${sim && sim !== "loading" ? similarView(sim) : ""}`;
  }

  function verdictView(v) {
    const lang = NAMES[v.verdict] ? v.verdict : null;
    const label = lang ? `Sources support the ${name(lang)} edition` : v.verdict === "both" ? "Sources say the claims are compatible" :
      v.verdict === "neither" ? "Sources contradict all editions" : v.verdict === "no sources" ? "No source page could be read" : "Sources do not settle it";
    return `<div class="verdict reveal ${lang || v.verdict === "both" ? "ok" : "no"}"><div>
      <span class="v">${esc(label)}</span>${v.confidence ? ` · ${esc(v.confidence)} confidence` : ""}
      ${v.source_quote ? `<q>“${esc(v.source_quote)}”${v.source_url ? ` <a href="${esc(v.source_url)}" target="_blank" rel="noopener">source ↗</a>` : ""}</q>` : ""}
      ${v.explanation ? `<div class="why">${citeLinks(esc(v.explanation), v.sources || [])}</div>` : ""}
      ${(v.sources || []).length ? `<ol>${v.sources.map((s, i) => `<li><span class="sn">S${i + 1}</span><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title || s.url)}</a> · ${esc(s.kind)}</li>`).join("")}</ol>` : ""}
    </div></div>`;
  }

  // "S1", "S2 and S3" in the model's explanation -> links to the numbered sources below it
  function citeLinks(text, sources) {
    return text.replace(/\bS(\d{1,2})\b/g, (m, n) => {
      const src = sources[n - 1];
      if (!src) return m;
      const host = (() => { try { return new URL(src.url).hostname.replace(/^www\./, ""); } catch { return ""; } })();
      return `<a class="cite" href="${esc(src.url)}" target="_blank" rel="noopener" title="${esc(src.title || src.url)}">${esc(host || m)}</a>`;
    });
  }

  function similarView(sim) {
    if (!sim.length) return `<div class="similar reveal"><div><div>No other article states this.</div></div></div>`;
    return `<div class="similar reveal"><div>${sim.map((h) => `<div><span class="s">${Math.round(h.similarity * 100)}%</span> ·
      <a href="${esc(wikipediaUrl(h.lang, h.title, h.text.split(/(?<=[.!?])\s/)[0]))}" target="_blank" rel="noopener">${esc(h.lang)}: ${esc(h.title)}</a>
      ${h.lang === page.lang ? "" : ` · <a href="${esc(translateUrl(h.lang, page.lang, h.text.slice(0, 500)))}" target="_blank" rel="noopener">Translate ↗</a>`}
      <q>${esc(h.text.slice(0, 160))}…</q></div>`).join("")}</div></div>`;
  }

  function coverageView() {
    const eds = S.coverage?.editions || [];
    if (!eds.length) return `<div class="empty"><p>${S.busy ? "Aligning…" : "No coverage data."}</p></div>`;
    return eds.map((c, i) => `<section class="cov" style="--i:${i}">
      <h2>${esc(name(c.lang))}</h2>
      <div class="line">Covers ${c.matched} of ${c.pivot_paragraphs} ¶ here · ${c.only_here} of its ${c.paragraphs} ¶ only there</div>
      ${c.missing_sections.length ? `<ul>${c.missing_sections.slice(0, 4).map((g) => `<li>Not in ${esc(c.lang)}: <b>${esc(g.section)}</b> (${g.count} ¶)<span class="smp">${esc(g.sample)}…</span></li>`).join("")}</ul>` : ""}
      ${c.only_sections.length ? `<ul>${c.only_sections.slice(0, 4).map((g) => `<li>Only in ${esc(c.lang)}: <a href="${esc(wikipediaUrl(c.lang, c.title, g.sample.split(/(?<=[.!?])\s/)[0]))}" target="_blank" rel="noopener"><b>${esc(g.section)}</b></a> (${g.count} ¶)<span class="smp">${esc(g.sample)}…</span></li>`).join("")}</ul>` : ""}
    </section>`).join("");
  }

  function historyView() {
    const h = S.history;
    if (!h) { loadHistory(); return `<div class="empty"><p>Loading…</p></div>`; }
    if (h.error) return `<div class="err">${esc(h.error)}</div>`;
    if (!h.findings.length) return `<div class="empty"><p>Nothing recorded yet.</p></div>`;
    return `<div class="hist">${h.findings.map((x) => `<div>${esc(x.what)} <span class="when">· ${esc(x.kind)} · ${esc(x.langs.join("/"))}<br>
      first seen ${esc(x.first_seen.replace("T", " ").slice(0, 16))}${x.resolved ? ` · <span class="res">resolved ${esc(x.resolved.replace("T", " ").slice(0, 16))}</span>` : " · open"}</span></div>`).join("")}</div>`;
  }

  // ---------- actions ----------
  root.addEventListener("click", (e) => {
    const t = e.target.closest("[data-act],[data-tab]");
    if (!t) return;
    if (t.dataset.tab) { S.tab = t.dataset.tab; schedule(); return; }
    const f = S.findings.get(t.dataset.id);
    switch (t.dataset.act) {
      case "close": toggle(false); break;
      case "analyze": run("all"); break;
      case "show": showInPage(f); break;
      case "verify": verify(f); break;
      case "similar": similar(f); break;
    }
  });

  function toggle(open = !root.classList.contains("open")) {
    root.classList.toggle("open", open);
    if (open && !S.busy && !S.done && page && !page.main) run("cached");
  }

  function stream(path, method, onEvent) {
    const p = chrome.runtime.connect({ name: "xl-stream" });
    p.onMessage.addListener(onEvent);
    p.postMessage({ url: cfg.backend.replace(/\/$/, "") + path, method });
    return p;
  }

  let clock = 0;
  function run(analyze) {
    if (port) port.disconnect();
    Object.assign(S, { busy: true, analyzing: analyze === "all", error: null, done: null, t0: performance.now(), history: null });
    if (analyze === "all") S.tab = "facts";
    schedule();
    const q = new URLSearchParams({ lang: page.lang, title: page.title, langs: cfg.langs, extra: String(cfg.extra), analyze });
    if (page.qid) q.set("qid", page.qid);
    clearInterval(clock);
    clock = setInterval(() => S.busy && updateHeader(), 1000);
    const stop = () => { S.busy = false; S.analyzing = false; clearInterval(clock); };
    port = stream("/check?" + q, "GET", ({ kind, data }) => {
      if (kind === "meta") S.editions = data.editions;
      else if (kind === "coverage") S.coverage = data;
      else if (kind === "finding") { S.findings.set(data.id, data); markPage(); }
      else if (kind === "progress") S.progress = { ...S.progress, ...data };
      else if (kind === "done") { S.done = data; stop(); markPage(); }
      else if (kind === "error") { S.error = data.message; stop(); }
      else if (kind === "end") stop();
      schedule();
    });
  }

  function verify(f) {
    const prev = S.verdicts[f.id];
    if (!f || (prev && !inconclusive(prev)) || (S.steps[f.id] && !prev)) return;
    delete S.verdicts[f.id]; delete S.verr[f.id];
    S.steps[f.id] = "Starting…"; schedule();
    stream("/verify/" + f.id, "POST", ({ kind, data }) => {
      if (kind === "step") S.steps[f.id] = data.text;
      else if (kind === "verdict") { S.verdicts[f.id] = data; delete S.steps[f.id]; }
      else if (kind === "error") { S.verr[f.id] = data.message; delete S.steps[f.id]; }  // button usable again
      schedule();
    });
  }

  function similar(f) {
    if (!f) return;
    const pos = f.positions.find((p) => p.lang === page.lang) || f.positions[0];
    S.similar[f.id] = "loading"; schedule();
    chrome.runtime.sendMessage({ type: "xl-json", url: `${cfg.backend.replace(/\/$/, "")}/similar/${pos.hash}?qid=${page.qid || ""}&q=${encodeURIComponent(pos.quote || "")}` }, (r) => {
      S.similar[f.id] = r?.ok ? r.data.hits || [] : []; schedule();
    });
  }

  function loadHistory() {
    if (!page.qid) { S.history = { error: "This article has no Wikidata item." }; return; }
    chrome.runtime.sendMessage({ type: "xl-json", url: `${cfg.backend.replace(/\/$/, "")}/history?qid=${page.qid}` }, (r) => {
      S.history = r?.ok ? r.data : { error: "Could not load history." }; schedule();
    });
  }

  // ---------- the article itself: highlights + gutter markers ----------
  const normCh = (c) => ({ "’": "'", "‘": "'", "“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "–": "-", "—": "-" }[c] || c).toLowerCase();

  function textIndex(p) {
    // visible text of a paragraph without footnote markers, whitespace collapsed, with a map back to DOM positions
    const map = []; let s = "";
    const walk = document.createTreeWalker(p, NodeFilter.SHOW_TEXT, {
      acceptNode: (n) => n.parentElement.closest("sup, .xl-pin, style") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
    for (let n; (n = walk.nextNode());) {
      const t = n.nodeValue;
      for (let i = 0; i < t.length; i++) {
        const ws = /\s/.test(t[i]);
        if (ws && (s.endsWith(" ") || !s.length)) continue;
        s += ws ? " " : normCh(t[i]); map.push([n, i]);
      }
    }
    return { s, map };
  }

  function findRange(quote) {
    const q = [...quote].map((c) => (/\s/.test(c) ? " " : normCh(c))).join("").replace(/ +/g, " ").trim();
    const paras = document.querySelectorAll("#mw-content-text .mw-parser-output p, #mw-content-text section > p");
    for (const p of paras) {
      const { s, map } = textIndex(p);
      let i = s.indexOf(q), len = q.length;
      if (i < 0) {
        const w = q.split(" ");
        if (w.length < 6) continue;
        const a = s.indexOf(w.slice(0, 5).join(" "));
        const b = a >= 0 ? s.indexOf(w.slice(-3).join(" "), a) : -1;
        if (a < 0 || b < 0) continue;
        i = a; len = b + w.slice(-3).join(" ").length - a;
      }
      const r = new Range();
      r.setStart(map[i][0], map[i][1]);
      const [en, eo] = map[Math.min(i + len - 1, map.length - 1)];
      r.setEnd(en, eo + 1);
      return { p, r };
    }
    return null;
  }

  const ranges = new Map(); // finding id -> {p, r}
  function markPage() {
    if (!window.CSS?.highlights) return;
    const hl = { fact: new Highlight(), framing: new Highlight() };
    for (const f of S.findings.values()) {
      const pos = f.positions.find((p) => p.lang === page.lang);
      if (!pos) continue;
      let got = ranges.get(f.id);
      if (got === undefined) { got = findRange(pos.quote); ranges.set(f.id, got); }
      if (!got) continue;
      hl[f.kind].add(got.r);
      if (!got.p.querySelector(".xl-pin")) {
        const b = document.createElement("button");
        b.className = "xl-pin"; b.dataset.id = f.id; b.dataset.kind = f.kind; b.setAttribute("aria-hidden", "true");
        b.tabIndex = -1; b.title = "Other language editions differ here: " + f.what;
        b.addEventListener("click", (e) => { e.preventDefault(); focusCard(f.id); });
        got.p.dataset.xl = f.kind; got.p.prepend(b);
      }
    }
    CSS.highlights.set("xl-fact", hl.fact);
    CSS.highlights.set("xl-framing", hl.framing);
  }

  function showInPage(f) {
    const got = ranges.get(f.id) ?? findRange(f.positions.find((p) => p.lang === page.lang).quote);
    if (!got) return;
    got.p.scrollIntoView({ behavior: "smooth", block: "center" });
    if (window.CSS?.highlights) {
      CSS.highlights.set("xl-focus", new Highlight(got.r));
      setTimeout(() => CSS.highlights.delete("xl-focus"), 2600);
    }
  }

  function focusCard(id) {
    const f = S.findings.get(id);
    S.tab = f.kind === "fact" ? "facts" : "framing";
    toggle(true); update();
    const el = R.list.querySelector(`.item[data-id="${id}"]`);
    if (el) {
      el.scrollIntoView({ block: "center", behavior: REDUCED ? "instant" : "smooth" });
      el.classList.remove("focus"); void el.offsetWidth; el.classList.add("focus");
    }
  }

  // ---------- Main Page: nothing to compare ----------
  function mainPage() {
    if (root.classList.contains("main")) return;
    root.classList.add("main");
    R.list.innerHTML = `<div class="empty egg"><p>Nothing to compare on the Main Page :D</p></div>`;
  }

  // ---------- start ----------
  chrome.runtime.onMessage.addListener((m) => { if (m.type === "xl-toggle") toggle(); });

  window.addEventListener("message", async (e) => {
    if (e.source !== window || e.data?.source !== "xlang-bridge" || page) return;
    const c = e.data.config;
    if (c.wgAction !== "view" || (c.wgNamespaceNumber !== 0 && !c.wgIsMainPage)) return;
    page = { qid: c.wgWikibaseItemId || "", rev: c.wgRevisionId, lang: globalThis.xlDemo?.lang || location.hostname.split(".")[0],
             title: c.wgPageName.replace(/_/g, " "), main: !!c.wgIsMainPage };
    try { cfg = { ...DEFAULTS, ...(await chrome.storage.sync.get(DEFAULTS)) }; } catch { /* defaults */ }
    if (cfg.langs === OLD_LANGS) cfg.langs = DEFAULTS.langs;
    document.documentElement.append(host);
    update();
    if (cfg.auto && !page.main) run("cached");  // cheap: editions, coverage and already-known findings; the model runs on request
  });
})();
