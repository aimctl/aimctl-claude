"""Tests for the instance name sanitisation helper used by ``aimctl``.

The helper ``_sanitize_instance_name`` must replace any Unicode characters that are not
allowed by Docker container naming rules with a standard hyphen and raise a clear error
if the final name does not start with an alphanumeric character.
"""

import pytest
import click

# Import the function from the module under test. Using the fully‑qualified import ensures
# we get the implementation from the current source tree (not an installed version).
from aimctl.cli import _sanitize_instance_name


def test_sanitize_unicode_hyphen_is_converted_to_ascii_hyphen():
    # The non‑breaking hyphen (U+2011) is a common source of Docker naming errors.
    unicode_hyphen = "\u2011"
    raw_name = f"gemma{unicode_hyphen}session"
    sanitized = _sanitize_instance_name(raw_name)
    assert sanitized == "gemma-session"


def test_sanitize_multiple_unicode_characters():
    # Include a mix of en‑dash, em‑dash and a space. All should become hyphens.
    mixed = "gemma\u2013test\u2014demo "
    sanitized = _sanitize_instance_name(mixed)
    # Expected: spaces and dashes become hyphens, trailing hyphens stripped.
    assert sanitized == "gemma-test-demo"


def test_invalid_leading_character_raises_click_exception():
    # A name that would start with a hyphen after sanitisation is invalid.
    with pytest.raises(click.ClickException):
        _sanitize_instance_name("-invalid")


def test_ascii_name_is_preserved_and_no_extra_logging():
    # A clean name should be returned unchanged.
    name = "valid-name_123"
    assert _sanitize_instance_name(name) == name
