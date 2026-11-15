"""Prompts. P_CLUSTER generalises experiments/npov/npov_run.py P_PAIR and experiments/night/xlang_compare.py PROMPT
(same rules for what is and is not a conflict) from two editions to all editions in one call."""

P_CLUSTER = """You help Wikipedia editors compare language editions of the same article. Below are passages from
{n} language editions about "{topic}". They were matched automatically because they seem to cover the same content;
some may only partly overlap.

{passages}

Task 1 - FACT CONFLICTS. List points where two or more editions state something about the SAME specific thing and the
statements cannot all be true: different numbers (casualties, counts, sizes), dates, years, names, places, outcomes,
who did what. NOT conflicts: one edition omitting something, extra detail, rounding ("about 37,000" vs "36,640"),
different scope or time period, translation differences, different but compatible wording.

Task 2 - FRAMING (neutral point of view). List places where an edition presents the SAME content in a clearly
non-neutral way that another edition does not: loaded or evaluative words, one side's name for an event used as if
neutral, opinions stated as fact, labels, one-sided emphasis. Judge wording, not facts. Neutral differences in style
are NOT framing.

Rules: quotes must be copied VERBATIM from the passage (original language, at most 30 words, no "..."). Use the
language codes shown in brackets. Most passages have no conflicts; return empty lists when there are none. Never
report a conflict about something only one edition mentions.

Reply with JSON only:
{{"fact_conflicts": [{{"what": "short English description of the disputed point",
                      "positions": [{{"lang": "xx", "value": "the disputed value only, in a normal English form, e.g. '12 October 1939' or '1,010'",
                                     "claim": "what this edition says, in English", "quote": "verbatim"}}]}}],
  "framing": [{{"what": "short English description", "lang": "xx", "quote": "verbatim from that edition",
               "compare_lang": "xx (an edition that is more neutral here)", "compare_quote": "verbatim, or empty",
               "favours": "which side or view the wording favours, or empty",
               "explanation": "one or two English sentences an editor can check"}}]}}
Each fact conflict needs at least two positions whose values really differ. If all editions give the same value it is
NOT a conflict: leave it out."""

P_VERIFY = """Language editions of Wikipedia disagree on a fact. Decide which claim the independent sources below
support. Wikipedia itself is NOT a source.

Disputed point: {what}
{positions}

Sources (excerpts of web pages; "cited by xx" means that edition cites it for this sentence, "search" means found by
web search):
{sources}

Use ONLY these excerpts, not your own knowledge. Reply with JSON only:
{{"verdict": "one of the language codes above | both | neither | unclear",
  "source": "S1|S2|...|none",
  "source_quote": "verbatim words (at most 40) from that source that settle it, or empty",
  "explanation": "one or two English sentences",
  "confidence": "high|medium|low"}}
verdict: a language code = the sources support that edition's claim and contradict the others; both = the claims are
compatible after all; neither = sources contradict all; unclear = the excerpts do not settle it."""


def passages_block(members, lang_name):
    return "\n\n".join(f'[{m["lang"]}] {lang_name.get(m["lang"], m["lang"])} Wikipedia, section "{m["section"] or "intro"}":\n'
                       f'<p lang="{m["lang"]}">{m["text"]}</p>' for m in members)
