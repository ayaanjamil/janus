"""Settings from the environment (Modal Secrets in the cloud), else from local .env files (development only).
Secrets are never printed."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(BACKEND))
ENV_FILES = [os.path.join(BACKEND, ".env.local"), os.path.join(ROOT, "wikiweb", ".env.local")]


def setting(name, default=None):
    if os.environ.get(name): return os.environ[name]
    for path in ENV_FILES:
        if not os.path.exists(path): continue
        for line in open(path):
            k, _, v = line.strip().partition("=")
            if k == name and v.strip().strip('"').strip("'"): return v.strip().strip('"').strip("'")
    return default


LANGS_DEFAULT = ["en", "fi", "sv"]  # always compared
# plus the EXTRA_DEFAULT other editions with the most external links (≈ references), then the longest: the language
# communities that invest most in this article (wiki.weight)
EXTRA_DEFAULT, EXTRA_MAX = 3, 5
LANG_NAME = {"en": "English", "fi": "Finnish", "sv": "Swedish", "de": "German", "fr": "French", "ru": "Russian",
             "uk": "Ukrainian", "es": "Spanish", "it": "Italian", "pl": "Polish", "et": "Estonian", "nl": "Dutch",
             "no": "Norwegian", "da": "Danish", "ja": "Japanese", "zh": "Chinese", "ar": "Arabic", "cs": "Czech",
             "eo": "Esperanto", "pt": "Portuguese", "ko": "Korean", "fa": "Persian", "he": "Hebrew", "hu": "Hungarian",
             "tr": "Turkish", "lt": "Lithuanian", "lv": "Latvian", "be": "Belarusian", "bg": "Bulgarian", "ro": "Romanian",
             "sr": "Serbian", "hr": "Croatian", "sk": "Slovak", "sl": "Slovenian", "el": "Greek", "ca": "Catalan",
             "id": "Indonesian", "vi": "Vietnamese", "hi": "Hindi", "ka": "Georgian", "hy": "Armenian", "az": "Azerbaijani",
             "kk": "Kazakh", "uz": "Uzbek", "simple": "Simple English", "nn": "Norwegian (Nynorsk)", "is": "Icelandic"}

KIMI_URL = (setting("VERDA_INFERENCE_BASE_URL") or "https://inference.verda.com").rstrip("/") + "/v1"
KIMI_MODEL = setting("XL_MODEL", "kimi-k3-1-pro")
KIMI_CONCURRENCY = int(setting("XL_KIMI_CONCURRENCY", "20"))
PRICE_IN, PRICE_OUT = 2.0, 10.0  # $ per million tokens, Kimi K3.1 Pro on Verda (as in wikiweb judge.ts)

# OpenAI-compatible chat providers. XL_PROVIDER picks the one the extension's backend uses (default gemini);
# compare_models.py runs several side by side.
# price: $ per million tokens (in, out)
PROVIDERS = {
    "kimi": {"url": KIMI_URL, "key": "VERDA_API_KEY", "model": KIMI_MODEL, "concurrency": KIMI_CONCURRENCY,
             "price": (PRICE_IN, PRICE_OUT), "extra": {"thinking": {"type": "disabled"}}},
    "gemma": {"url": (setting("GEMMA_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/"),
              "key": "GEMINI_API_KEY", "model": setting("GEMMA_MODEL", "gemma-4-31b-it"),
              "concurrency": int(setting("XL_GEMMA_CONCURRENCY", "8")),
              "price": (float(setting("GEMMA_PRICE_IN", "0")), float(setting("GEMMA_PRICE_OUT", "0"))),
              # Gemma 4 thinks by default and its reasoning can use up max_tokens before the answer; "minimal" turns it
              # off (like Kimi's thinking: disabled). JSON mode makes the reply plain JSON.
              "extra": {"reasoning_effort": setting("GEMMA_REASONING", "minimal"), "response_format": {"type": "json_object"}}},
    # Gemini on the same key and endpoint. Prices: AI Studio paid tier, Nov 2026 (3.8 Flash doubles on 1 Jan 2027).
    # 3.8 Flash cannot switch thinking off ("minimal" is refused), so it runs at "low".
    "gemini": {"url": (setting("GEMMA_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/"),
               "key": "GEMINI_API_KEY", "model": setting("GEMINI_MODEL", "gemini-3.8-flash"),
               "concurrency": int(setting("XL_GEMINI_CONCURRENCY", "20")), "price": (0.75, 3.75), "min_tokens": 4000,
               "extra": {"reasoning_effort": setting("GEMINI_REASONING", "low"), "response_format": {"type": "json_object"}}},
    # Gemini 4 Hydrogen: also cannot switch thinking off; at "low" it still thinks ~1k tokens per call
    "hydrogen": {"url": (setting("GEMMA_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/"),
                 "key": "GEMINI_API_KEY", "model": "gemini-4-hydrogen",
                 "concurrency": int(setting("XL_GEMINI_CONCURRENCY", "20")), "price": (1.50, 7.50), "min_tokens": 6000,
                 "extra": {"reasoning_effort": setting("HYDROGEN_REASONING", "low"), "response_format": {"type": "json_object"}}},
    "gemini-lite": {"url": (setting("GEMMA_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/"),
                    "key": "GEMINI_API_KEY", "model": setting("GEMINI_LITE_MODEL", "gemini-3.5-flash-lite"),
                    "concurrency": int(setting("XL_GEMINI_CONCURRENCY", "20")), "price": (0.30, 2.50),
                    "extra": {"reasoning_effort": "minimal", "response_format": {"type": "json_object"}}},
}
PROVIDER = setting("XL_PROVIDER", "gemini")  # chosen 14 Nov, see README "Model choice"
if PROVIDER not in PROVIDERS: raise ValueError(f"XL_PROVIDER must be one of {list(PROVIDERS)}")
MODEL = PROVIDERS[PROVIDER]["model"]  # part of the verdict cache key
# Verdicts by earlier models are still served for the passage groups they covered, under their own keys, so findings,
# their ids, source checks and History stay exactly as they were; the current model only sees groups never compared.
LEGACY_MODELS = [m for m in setting("XL_LEGACY_MODELS", "kimi-k3-1-pro").split(",") if m and m != MODEL]

MIN_COS = float(setting("XL_MIN_COS", "0.62"))
MAX_CLUSTERS = int(setting("XL_MAX_CLUSTERS", "20"))
MAX_PARAS = int(setting("XL_MAX_PARAS", "250"))
PROMPT_VER = "c4"

# Wikimedia gives clients whose User-Agent has contact information (a URL or email) 200 requests/min instead of 10
CONTACT = setting("XL_CONTACT", "https://github.com/ayaanjamil/mariadb-challenge")
UA = f"xlang-lens/0.2 ({CONTACT + '; ' if CONTACT else ''}cross-language Wikipedia comparison) httpx"
