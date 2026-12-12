"""Every user-visible English text has a German translation (the users work in German)."""
from __future__ import annotations

import ast
import os

import tiffmerger
from tiffmerger import i18n

PKG = os.path.dirname(os.path.abspath(tiffmerger.__file__))
# call name -> positions of user-visible text arguments that must go through tr()
_RAW_TEXT_ARGS = {"_run_busy": [1], "show_message": [0]}


def _sources():
    for root, _, files in os.walk(PKG):
        if os.path.basename(root) == "i18n":
            continue
        for f in files:
            if f.endswith(".py"):
                p = os.path.join(root, f)
                with open(p, encoding="utf-8") as fh:
                    yield os.path.relpath(p, PKG), ast.parse(fh.read())


def _name(call: ast.Call) -> str | None:
    return getattr(call.func, "id", None) or getattr(call.func, "attr", None)


def _german() -> dict:
    i18n.set_language("de")
    try:
        i18n._load()
        return dict(i18n._DE)
    finally:
        i18n.set_language("en")


def test_every_tr_text_has_a_german_translation():
    de = _german()
    missing = []
    for path, tree in _sources():
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and _name(n) in ("tr", "_pl", "tr_n"):
                texts = n.args[:1] if _name(n) == "tr" else n.args[1:3]
                missing += [f"{path}:{n.lineno} {a.value!r}" for a in texts
                            if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value not in de]
    assert not missing, "add these to tiffmerger/i18n/de_*.py:\n" + "\n".join(missing)


def test_busy_and_toast_texts_are_translated():
    raw = []
    for path, tree in _sources():
        for n in ast.walk(tree):
            if isinstance(n, ast.Call):
                for i in _RAW_TEXT_ARGS.get(_name(n), []):
                    a = n.args[i] if i < len(n.args) else None
                    if isinstance(a, ast.Constant) and isinstance(a.value, str):
                        raw.append(f"{path}:{n.lineno} {a.value!r}")
    assert not raw, "wrap these texts in tr():\n" + "\n".join(raw)


def test_tr_n_picks_singular_and_plural():
    i18n.set_language("en")
    assert i18n.tr_n(1, "{n} file", "{n} files") == "1 file"
    assert i18n.tr_n(3, "{n} file", "{n} files") == "3 files"
