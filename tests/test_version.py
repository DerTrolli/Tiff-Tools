"""The version number and the changelog stay in step."""
import re

from tiffmerger.version import __version__, read_changelog


def test_version_is_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_changelog_has_entry_for_current_version():
    text = read_changelog()
    first = re.search(r"^## Version (\d+\.\d+\.\d+)", text, re.M)
    assert first, "no version heading in CHANGELOG.md"
    assert first.group(1) == __version__, "newest CHANGELOG entry must match tiffmerger/version.py"
