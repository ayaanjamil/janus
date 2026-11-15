"""Text helpers. parse_json, best_window, claim_terms, html_text and WIKI_DOMAINS are copied from
experiments/npov/npov_lib.py (kept in sync by hand; this package is deployed on its own)."""
import html, json, re, unicodedata

WIKI_DOMAINS = re.compile(
    r"(wikipedia\.org|wikimedia\.org|wikidata\.org|wiktionary\.org|wikisource\.org|wikibooks\.org|wikinews\.org|"
    r"wikiquote\.org|wikivoyage\.org|wikiversity\.org|wikiwand\.com|dbpedia|wiki2\.org|wikizero|wikimili|wikiless|"
    r"kiwix|grokipedia|imtqy\.com|clever-geek|newworldencyclopedia|infogalactic|everybodywiki|alchetron|justapedia|"
    r"explained\.today|detailedpedia|academic\.ru|en-academic\.com|thefreedictionary\.com|fandom\.com|"
    r"wikiwix|wikiredia|wiki\.edu\.vn|bunkeratlas\.com|duckduckgo\.com|"
    r"wikipedia-org|zproxy\.org|exa\.ai/library)", re.I)  # proxied Wikipedia (en-m-wikipedia-org.zproxy.org), Exa's own summaries


def parse_json(text):
    t = re.split(r"</think>|</thought>", text or "")[-1]
    t = re.sub(r"^```(?:json)?|```$", "", t.strip(), flags=re.M)
    m = re.search(r"\{.*\}", t, re.S)
    if not m: return None
    try: return json.loads(m.group(0))
    except Exception:
        try: return json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except Exception: return None


def best_window(text, terms, size=2200):
    if len(text) <= size: return text
    low = text.lower()
    best, best_s = 0, -1
    for start in range(0, max(1, len(text) - size), 300):
        w = low[start:start + size]
        s = sum(w.count(t) * (3 if any(c.isdigit() for c in t) else 1) for t in terms)
        if s > best_s: best, best_s = start, s
    return text[best:best + size]


def claim_terms(*texts):
    words = set()
    for t in texts:
        for w in re.findall(r"\w[\w.,:-]*\w|\d", (t or "").lower()):
            w = w.strip(".,:")
            if len(w) >= 5 or any(c.isdigit() for c in w): words.add(w)
    return [w for w in words if w not in {"which", "there", "their", "about", "where", "while"}]


def html_text(page):
    page = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|form)\b.*?</\1>", " ", page)
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", page)
    page = re.sub(r"(?i)<(br|p|div|li|h\d|tr)\b[^>]*>", "\n", page)
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return (html.unescape(title.group(1)).strip() if title else ""), text.strip()


# ---------- quote location (the quote guard) ----------

_QMAP = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "–": "-", "—": "-",
                       " ": " ", " ": " ", " ": " "})


def _norm_chars(s):
    return unicodedata.normalize("NFC", s).translate(_QMAP).lower()


def locate(text, quote):
    """Find `quote` in `text`, tolerating case, quote/dash styles, whitespace and '...' elisions.
    Returns the exact span of `text` (start, end) or None."""
    if not quote or not text: return None
    t = _norm_chars(text)
    pieces = [p for p in re.split(r"\s*(?:\.{3}|…)\s*", _norm_chars(quote).strip(" \"'")) if p.strip()]
    if not pieces: return None

    def find(piece, start=0):
        words = re.findall(r"\w+|[^\w\s]", piece)
        if not words: return None
        pat = r"\W*".join(re.escape(w) for w in words if re.match(r"\w", w)) if len(words) > 1 else re.escape(words[0])
        m = re.compile(pat, re.S).search(t, start)
        return (m.start(), m.end()) if m else None

    first = find(pieces[0])
    if not first:
        # model shortened/paraphrased a little: accept if the first 6 and last 4 words are there, in order
        w = re.findall(r"\w+", pieces[0])
        if len(w) < 8: return None
        a = find(" ".join(w[:6])); b = a and find(" ".join(w[-4:]), a[1])
        if not (a and b) or b[1] - a[0] > len(pieces[0]) * 1.6: return None
        first = (a[0], b[1])
    end = first[1]
    for p in pieces[1:]:
        nxt = find(p, end)
        if not nxt: break
        end = nxt[1]
    return first[0], end
