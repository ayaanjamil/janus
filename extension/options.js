const DEFAULTS = { backend: "https://janus.ayaanjamil.com/api", langs: "en,fi,sv", extra: 3, auto: true };
const $ = (id) => document.getElementById(id);
chrome.storage.sync.get(DEFAULTS).then((c) => {
  $("backend").value = c.backend; $("langs").value = c.langs === "en,fi,sv,de,fr,ru" ? DEFAULTS.langs : c.langs;
  $("extra").value = c.extra; $("auto").checked = c.auto;
});
$("save").addEventListener("click", async () => {
  await chrome.storage.sync.set({
    backend: $("backend").value.trim().replace(/\/$/, ""),
    langs: $("langs").value.replace(/\s/g, ""),
    extra: Math.max(0, Math.min(5, Number($("extra").value) || 0)),
    auto: $("auto").checked,
  });
  $("ok").textContent = "Saved. Reload the Wikipedia tab.";
});
