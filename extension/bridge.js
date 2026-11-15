// Runs in the page's own JavaScript world: reads MediaWiki's config and hands it to content.js.
(function () {
  function send() {
    if (!window.mw || !mw.config) return false;
    const c = mw.config.get(["wgWikibaseItemId", "wgRevisionId", "wgPageContentLanguage", "wgPageName",
      "wgAction", "wgNamespaceNumber", "wgIsArticle", "wgIsMainPage"]);
    window.postMessage({ source: "xlang-bridge", config: c }, location.origin);
    return true;
  }
  if (!send()) {
    let n = 0;
    const t = setInterval(() => { if (send() || ++n > 40) clearInterval(t); }, 100);
  }
})();
