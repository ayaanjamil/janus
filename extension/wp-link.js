// Port of wikiweb/src/lib/wp-link.ts: link to a Wikipedia article with a passage highlighted (scroll-to-text fragment).
// Long passages use first and last words only, because footnote markers ([12]) inside sentences break exact matches.
(function () {
  function enc(s) {
    return encodeURIComponent(s).replace(/-/g, "%2D").replace(/,/g, "%2C").replace(/&/g, "%26");
  }
  const words = (s) =>
    s.replace(/\[\d+\]/g, " ").replace(/[.!?;:,"”“'’»«]+$/, "").replace(/^["”“'’,«»]+/, "").trim().split(/\s+/).filter(Boolean);

  function textFragment(quote) {
    const pieces = (quote || "").split(/\s*(?:\.{3}|…)\s*/).map(words).filter((p) => p.length);
    if (!pieces.length) return "";
    const first = pieces[0], last = pieces[pieces.length - 1];
    if (pieces.length === 1 && first.length <= 6) return "#:~:text=" + enc(first.join(" "));
    return "#:~:text=" + enc(first.slice(0, 4).join(" ")) + "," + enc(last.slice(-3).join(" "));
  }
  function wikipediaUrl(lang, title, quote) {
    const base = globalThis.xlDemo ? `/${lang}` : `https://${lang}.wikipedia.org`;  // demo site keeps links in the demo
    return `${base}/wiki/${encodeURIComponent(title.replaceAll(" ", "_"))}` + textFragment(quote);
  }
  globalThis.xlWpLink = { textFragment, wikipediaUrl };
})();
