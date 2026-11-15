"""Parsoid HTML of an article -> paragraphs with the reference URLs attached at their character offsets."""
import hashlib, re

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .util import WIKI_DOMAINS

SKIP_SECTIONS = {
    # fi
    "lähteet", "viitteet", "kirjallisuutta", "aiheesta muualla", "katso myös", "lisätietoja", "huomautukset", "kirjallisuus",
    # sv
    "källor", "referenser", "noter", "litteratur", "se även", "externa länkar", "vidare läsning", "fotnoter",
    # en
    "references", "notes", "see also", "external links", "further reading", "bibliography", "sources", "citations",
    "footnotes", "works cited", "notes and references",
    # de
    "einzelnachweise", "literatur", "weblinks", "siehe auch", "anmerkungen", "quellen", "belege",
    # fr
    "notes et références", "voir aussi", "liens externes", "bibliographie", "références", "articles connexes", "sources",
    # ru
    "примечания", "литература", "ссылки", "см. также", "источники", "комментарии",
}
_MARK = re.compile(r"⟦([^⟧]*)⟧")
NUM = re.compile(r"(?<![\w.,])(\d{1,3}(?:[   .,'’]\d{3})+|\d+(?:[.,]\d+)?)(?![\w])")


def para_hash(lang, text):
    return hashlib.sha1(f"{lang}|{text}".encode()).hexdigest()[:16]


def numbers(text):
    """Language-independent number fingerprint: '36 640', '36,640', '36.640' -> '36640'; decimals kept."""
    out = set()
    for m in NUM.finditer(text):
        s = m.group(1)
        if re.fullmatch(r"\d{1,3}(?:[   .,'’]\d{3})+", s): s = re.sub(r"\D", "", s)
        else: s = s.replace(",", ".")
        out.add(s)
    return sorted(out)


def _chunks(text, limit=1500):
    if len(text) <= limit: return [text]
    out, cur = [], ""
    for s in re.split(r"(?<=[.!?])\s+", text):
        if cur and len(cur) + len(s) + 1 > limit:
            out.append(cur); cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur: out.append(cur)
    return out


def _references(tree):
    refs = {}
    for li in tree.css('li[id^="cite_note"]'):
        body = li.css_first(".mw-reference-text") or li
        urls = []
        for a in body.css("a"):
            h = a.attributes.get("href") or ""
            if h.startswith("//"): h = "https:" + h
            if h.startswith("http") and not WIKI_DOMAINS.search(h) and h not in urls: urls.append(h)
        refs[li.attributes["id"]] = {"text": re.sub(r"\s+", " ", body.text()).strip()[:300], "urls": urls[:3]}
    return refs


def _section_of(node):
    sec = node.parent
    while sec is not None and sec.tag != "section": sec = sec.parent
    if sec is None: return ""
    for child in sec.iter():
        if child.tag in ("h2", "h3", "h4", "h5"): return child.text().strip()
        if child.tag == "p": break
    return ""


def paragraphs(html, lang, max_paras=250):
    """-> [{hash, lang, section, text, nums, refs: [[offset, note_id]]}], {note_id: {text, urls}}"""
    tree = HTMLParser(html)
    refs = _references(tree)
    out = []
    for p in tree.css("section > p"):
        section = _section_of(p)
        if section.lower().strip() in SKIP_SECTIONS: continue
        for sup in p.css("sup.mw-ref"):
            a = sup.css_first("a")
            href = (a.attributes.get("href") if a else "") or ""
            sup.replace_with("⟦" + href.partition("#")[2] + "⟧")
        for junk in p.css("sup, style, .mw-empty-elt, .noprint"):
            junk.decompose()
        raw = re.sub(r"\s+", " ", p.text()).strip()
        # strip reference markers, remembering where they were
        text, marks, last = "", [], 0
        for m in _MARK.finditer(raw):
            text += raw[last:m.start()]; last = m.end()
            if m.group(1): marks.append((len(text.rstrip()), m.group(1)))
        text += raw[last:]
        text = re.sub(r"\s+([.,;:])", r"\1", text).strip()
        if len(text) < 80: continue
        pos = 0
        for piece in _chunks(text):
            if len(piece) < 80: pos += len(piece) + 1; continue
            pm = [[o - pos, n] for o, n in marks if pos <= o <= pos + len(piece) + 1]
            out.append({"hash": para_hash(lang, piece), "lang": lang, "section": section, "text": piece,
                        "nums": numbers(piece), "refs": pm})
            pos += len(piece) + 1
        if len(out) >= max_paras: break
    used = {n for p in out for _, n in p["refs"]}
    return out, {k: v for k, v in refs.items() if k in used}


def refs_at(para, span, notes):
    """References cited by the sentence holding `span` (start, end) of the paragraph; else all of the paragraph's."""
    text = para["text"]
    end = span[1]
    m = re.compile(r"[.!?](?=\s|$)").search(text, end)
    sent_end = m.end() if m else len(text)
    ids = [n for o, n in para["refs"] if span[0] <= o <= sent_end + 1]
    how = "sentence"
    if not ids:
        ids, how = [n for _, n in para["refs"]], "paragraph"
    seen, out = set(), []
    for n in ids:
        if n in seen or n not in notes: continue
        seen.add(n); out.append(notes[n])
    return out, how
