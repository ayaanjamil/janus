// Service worker: (1) toolbar button toggles the drawer, (2) badge with the discrepancy count, (3) all backend calls.
// Backend calls go through here (extension host permissions) rather than from the page, so the Wikipedia page's
// CORS and Chrome's local-network rules don't apply. Server-sent events are parsed and forwarded over a port.

chrome.action.onClicked.addListener((tab) => {
  if (tab.id) chrome.tabs.sendMessage(tab.id, { type: "xl-toggle" }).catch(() => {});
});

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg.type === "xl-badge" && sender.tab?.id) {
    const n = msg.count || 0;
    chrome.action.setBadgeText({ tabId: sender.tab.id, text: msg.text ?? (msg.busy ? "…" : n ? String(n) : "") });
    chrome.action.setBadgeBackgroundColor({ tabId: sender.tab.id, color: msg.facts ? "#bf3c2c" : "#3366cc" });
    return;
  }
  if (msg.type === "xl-json") {
    fetch(msg.url, { method: msg.method || "GET" })
      .then((r) => r.json())
      .then((data) => reply({ ok: true, data }))
      .catch((e) => reply({ ok: false, error: String(e) }));
    return true; // async reply
  }
});

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "xl-stream") return;
  const ctrl = new AbortController();
  port.onDisconnect.addListener(() => ctrl.abort());
  port.onMessage.addListener(async (msg) => {
    try {
      const r = await fetch(msg.url, { method: msg.method || "GET", signal: ctrl.signal, headers: { Accept: "text/event-stream" } });
      if (!r.ok) throw new Error(`backend answered ${r.status}`);
      const reader = r.body.getReader();
      const dec = new TextDecoder();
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
          try { port.postMessage({ kind, data: JSON.parse(data) }); } catch { /* ignore malformed */ }
        }
      }
      port.postMessage({ kind: "end" });
    } catch (e) {
      if (!ctrl.signal.aborted) {
        try { port.postMessage({ kind: "error", data: { message: "Cannot reach the Janus backend: " + e.message } }); } catch {}
      }
    }
  });
});
