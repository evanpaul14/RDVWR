"""Best-effort language detection for post/comment text (drives the translate button).

Needs the optional `py3langid` package; without it detect_lang() raises nothing and returns
UNAVAILABLE so the frontend falls back to showing the button everywhere.

py3langid's model is ~70 MB once unpacked (a 39 MB byte-transition table and a 28 MB
feature-weight table), and loading it the stock way decompresses it into private memory
on every start: ~120 MB of the server's resident memory and ~2.5s on a Pi. Instead,
core/langmodel.py unpacks it once into a flat cache file, and this module memory-maps it.
The OS then pages in only the parts that are touched, can drop them again under memory
pressure, and shares them between gunicorn workers. Classification still runs through
py3langid's own LanguageIdentifier, so results are identical."""
import logging
import re
import threading
from functools import lru_cache

from types import SimpleNamespace

from core import langmodel

log = logging.getLogger(__name__)

_identifier = None
_load_lock = threading.Lock()


def _get_identifier():
    global _identifier
    if _identifier is None:
        with _load_lock:
            if _identifier is None:
                _identifier = langmodel.load()
    return _identifier


def _detect_langs(text):
    """[obj(.lang, .prob)] for the most likely language."""
    lang, prob = _get_identifier().classify(text)
    return [SimpleNamespace(lang=lang, prob=float(prob))]


# py3langid: ~1ms/call on a Pi (numpy). Not installed -> detect_langs is None.
detect_langs = _detect_langs if langmodel.AVAILABLE else None

UNAVAILABLE = object()
MIN_LETTERS = 40      # shorter text is too ambiguous: detectors call short English "da"/"cy"/"af" at ~100%
MAX_CHARS = 250
MIN_PROB = 0.8
_STRIP_RE = re.compile(r'!\[[^\]]*\]\([^)]*\)|https?://\S+|[/\\]?[ru]/\w+|[*_~`>#\[\]()|]')
# detector codes -> the base codes browsers report in navigator.language
_ALIASES = {'zh-cn': 'zh', 'zh-tw': 'zh', 'nb': 'no', 'nn': 'no', 'iw': 'he'}


# Distinctive English function words (none are common words in other major languages). Most
# comments are English, so obvious English skips the detector.
_EN_WORDS = frozenset('the and that this with have not you they are but for just would what from your was were been their there about which when will'.split())
_WORD_RE = re.compile(r"[A-Za-z']+")


def _obviously_english(text):
    words = _WORD_RE.findall(text)
    if len(words) < 8 or not text.isascii():
        return False
    hits = sum(w.lower() in _EN_WORDS for w in words)
    return hits >= 3 and hits / len(words) >= 0.2


def warm_up():
    """Open the detector's model now instead of on the first request (unpacking it into
    the cache file first if this is the first start: ~2.5s on a Pi)."""
    if detect_langs is not None:
        def run():
            try:
                _get_identifier()
            except Exception:   # the first request will try again and log through _detect
                log.exception("language detector failed to load")
        threading.Thread(target=run, daemon=True).start()


def detect_lang(text):
    """Two-letter code of the dominant language, None if too short/uncertain, or
    UNAVAILABLE when no detector is installed."""
    if detect_langs is None:
        return UNAVAILABLE
    text = _STRIP_RE.sub(' ', text or '')[:MAX_CHARS]
    if sum(c.isalpha() for c in text) < MIN_LETTERS:
        return None
    return _detect(text)


@lru_cache(maxsize=4096)
def _detect(text):
    if _obviously_english(text):
        return 'en'
    try:
        best = detect_langs(text)[0]
    except Exception:
        return None
    if best.prob < MIN_PROB:
        return None
    return _ALIASES.get(best.lang, best.lang)


def lang_fields(text):
    """{'lang': code-or-None} for a payload, or {} when detection is unavailable."""
    lang = detect_lang(text)
    return {} if lang is UNAVAILABLE else {'lang': lang}
