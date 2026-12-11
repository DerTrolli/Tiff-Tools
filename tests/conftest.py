import pytest

from tiffmerger.i18n import set_language


@pytest.fixture(autouse=True)
def _english_ui():
    """Tests assert English source strings."""
    set_language("en")
    yield
    set_language("en")
