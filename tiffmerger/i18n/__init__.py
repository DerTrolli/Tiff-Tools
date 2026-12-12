"""Tiny translation layer. Source strings are English; German is the default UI language.

Usage:
    from ..i18n import tr
    tr("Match points")
    tr("Added {n} sheets.", n=3)        # str.format placeholders, translated template

Dictionaries live in `de_main.py` and `de_views.py` (merged here). Missing keys fall back to
English. `tr_core()` translates dynamic messages produced by the (English-only) core modules
via regex patterns registered in the dictionaries' `PATTERNS` lists.
"""
from __future__ import annotations

import re

_LANG = "de"
_DE: dict[str, str] = {}
_PATTERNS: list[tuple[re.Pattern, str]] = []
_loaded = False

LANGUAGES = {"de": "Deutsch", "en": "English"}


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    for modname in ("de_main", "de_views", "de_convert", "de_split"):
        try:
            mod = __import__(f"{__name__}.{modname}", fromlist=["DE"])
        except ImportError:
            continue
        _DE.update(getattr(mod, "DE", {}))
        for pat, rep in getattr(mod, "PATTERNS", []):
            _PATTERNS.append((re.compile(pat), rep))


def set_language(lang: str) -> None:
    global _LANG
    _LANG = lang if lang in LANGUAGES else "de"


def language() -> str:
    return _LANG


def tr(text: str, **kw) -> str:
    if _LANG == "de":
        _load()
        text = _DE.get(text, text)
    return text.format(**kw) if kw else text


def tr_n(n: int, one: str, many: str, **kw) -> str:
    """Translate the singular or plural template (both contain {n}) and fill it in."""
    return tr(one if n == 1 else many, n=n, **kw)


def tr_core(message: str) -> str:
    """Translate a dynamic English message from the core (e.g. align verdicts)."""
    if _LANG != "de" or not message:
        return message
    _load()
    if message in _DE:
        return _DE[message]
    out = message
    for pat, rep in _PATTERNS:
        out = pat.sub(rep, out)
    return out


def num(value: float, decimals: int = 1) -> str:
    """Format a number for UI text with the language's decimal separator (comma in German)."""
    s = f"{value:.{decimals}f}"
    return s.replace(".", ",") if _LANG == "de" else s


def signed(value: float, decimals: int = 1) -> str:
    """Like num() but with an explicit sign ('+0,01', '−0,1' uses a proper minus sign)."""
    s = num(abs(value), decimals)
    return ("+" if value >= 0 else "−") + s
