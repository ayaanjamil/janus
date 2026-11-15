"""Chat client for OpenAI-compatible providers (config.PROVIDERS): Kimi K3.1 Pro on Verda with thinking off, or Gemma
on Google AI Studio. Async, bounded concurrency per provider, retries."""
import asyncio, time

import httpx

from .config import PROVIDER, PROVIDERS, setting
from .util import parse_json

_sems = {}
_client = None


def _init(provider):
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=120, limits=httpx.Limits(max_connections=48))
    if provider not in _sems:
        _sems[provider] = asyncio.Semaphore(PROVIDERS[provider]["concurrency"])


async def chat_json(prompt, max_tokens=1500, provider=None):
    """-> (parsed JSON or None, usage dict with in/out/ms/usd; 'raw' holds the text when it could not be parsed)"""
    provider = provider or PROVIDER
    cfg = PROVIDERS[provider]
    _init(provider)
    key = setting(cfg["key"])
    body = {"model": cfg["model"], "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max(max_tokens, cfg.get("min_tokens", 0)),  # thinking models spend part of it on reasoning
            "temperature": 0, **cfg["extra"]}
    last = "gave up"
    async with _sems[provider]:
        for attempt in range(7):
            t = time.time()
            try:
                r = await _client.post(cfg["url"] + "/chat/completions", json=body,
                                       headers={"Authorization": f"Bearer {key}"})
                if r.status_code in (429, 500, 502, 503, 504, 529):
                    last = f"HTTP {r.status_code}"
                    await asyncio.sleep(min(30, 2 * 2 ** attempt)); continue
                if r.status_code >= 400:
                    return None, {"in": 0, "out": 0, "ms": 0, "usd": 0, "error": f"HTTP {r.status_code}: {r.text[:300]}"}
                d = r.json()
                text = d["choices"][0]["message"].get("content") or ""
                u = d.get("usage") or {}
                pi, po = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
                po = max(po, u.get("total_tokens", 0) - pi)  # Google leaves thinking tokens (billed) out of completion_tokens
                res = parse_json(text)
                usage = {"in": pi, "out": po, "ms": int((time.time() - t) * 1000),
                         "usd": pi / 1e6 * cfg["price"][0] + po / 1e6 * cfg["price"][1]}
                if res is None: usage["raw"] = text[:2000]
                return res, usage
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = type(e).__name__
                await asyncio.sleep(min(30, 2 * 2 ** attempt))
    return None, {"in": 0, "out": 0, "ms": 0, "usd": 0, "error": last}
