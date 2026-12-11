"""TIFF Tools version (semantic versioning, see CHANGELOG.md).

MAJOR.MINOR.PATCH:
  PATCH (1.0.1) – bug fixes only
  MINOR (1.1.0) – new features or medium changes
  MAJOR (2.0.0) – after several larger additions / reworks
Bump this together with a new entry at the top of CHANGELOG.md.
"""
from __future__ import annotations

import os
import sys

__version__ = "1.0.0"
RELEASE_DATE = "2026-12-11"


def changelog_path() -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "CHANGELOG.md")


def read_changelog() -> str:
    try:
        with open(changelog_path(), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return f"# TIFF Tools {__version__}\n"
