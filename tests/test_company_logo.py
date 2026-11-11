"""A company's logo: a small raster image data URL, removable, never anything else."""

import pytest

from app.core.exceptions import BadRequestException
from app.services.company.company_service import MAX_LOGO_CHARS, clean_logo

PNG = "data:image/png;base64,iVBORw0KGgo="


def test_a_small_image_is_kept():
    assert clean_logo(PNG) == PNG
    assert clean_logo("  " + PNG + " ") == PNG
    assert clean_logo("data:image/jpeg;base64,/9j/4AAQ") and clean_logo("data:image/webp;base64,UklGRg==")


def test_empty_removes_the_logo():
    assert clean_logo("") is None and clean_logo(None) is None and clean_logo("   ") is None


@pytest.mark.parametrize("bad", [
    "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=",   # can carry script
    "https://example.com/logo.png",                  # a link is not stored, and could be tracked
    "data:text/html;base64,PGgxPg==",
    "javascript:alert(1)",
])
def test_anything_that_is_not_a_raster_image_is_refused(bad):
    with pytest.raises(BadRequestException):
        clean_logo(bad)


def test_an_oversized_image_is_refused():
    with pytest.raises(BadRequestException):
        clean_logo("data:image/png;base64," + "A" * MAX_LOGO_CHARS)
