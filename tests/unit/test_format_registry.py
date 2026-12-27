"""Unit tests for deduplicated native format registry and aliases (P2)."""

from __future__ import annotations

import pytest

from garex.backends.native.base import get_native_format, list_native_formats


def test_list_native_formats_no_duplicates() -> None:
    formats = list_native_formats()
    tags = [f.tag.upper() for f in formats]
    assert len(tags) == len(set(tags)), f"Duplicate tags found: {tags}"
    ids = [id(f) for f in formats]
    assert len(ids) == len(set(ids)), "Duplicate format instances found in list_native_formats()"


@pytest.mark.parametrize(
    ("alias", "expected_tag"),
    [
        ("BURIKO", "BURIKO ARC"),
        ("BURIKO_ARC", "BURIKO ARC"),
        ("BGI", "BURIKO ARC"),
        ("CARAMEL", "ARC3"),
        ("CARAMELBOX", "ARC3"),
        ("PCK", "PCK/CIRCUS"),
        ("FFA", "FFA/DAT"),
        ("BLACKPACKAGE", "FFA/DAT"),
        ("JDAT", "FFA/JDAT"),
        ("FFA_ARC", "FFA/ARC"),
        ("FVP", "BIN/ACPXPK"),
        ("ACPXPK", "BIN/ACPXPK"),
        ("AOSV2", "AOSv2"),
        ("AOS2", "AOSv2"),
        ("LILIM", "AOS"),
        ("MAJIROARC", "MAJIRO"),
        ("NEKOPACK4", "NEKOPACK/4"),
        ("NEKOPACK", "NEKOPACK/4"),
        ("WAFFLE", "NEKOPACK/4"),
        ("VALKYRIA", "DAT/VALKYRIA"),
        ("WILL", "ARC/Will"),
        ("WILL_ARC", "ARC/Will"),
    ],
)
def test_aliases_resolve_to_primary_singleton(alias: str, expected_tag: str) -> None:
    primary = get_native_format(expected_tag)
    resolved = get_native_format(alias)
    assert primary is not None
    assert resolved is primary
