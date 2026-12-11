"""Persistent user preferences (language, appearance) via QSettings (Windows registry,
HKCU\\Software\\TIFF Tools)."""
from __future__ import annotations

from PySide6.QtCore import QSettings

DEFAULTS = {"language": "de", "theme": "light"}


def _s() -> QSettings:
    return QSettings("TIFF Tools", "TIFF Tools")


def get(key: str) -> str:
    v = _s().value(key, DEFAULTS.get(key))
    return str(v) if v is not None else DEFAULTS.get(key, "")


def put(key: str, value: str) -> None:
    s = _s()
    s.setValue(key, value)
    s.sync()
