"""Unit tests for v0.2.0 API upgrades, safe replace_entries, and YPF tiny archive fix."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

import garex
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.ypf import YpfFormat
from garex.errors import CorruptArchiveError


def test_archive_read_and_open_in_memory(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "hello.txt").write_bytes(b"Hello GarEx v0.2!")
    (src / "nested").mkdir()
    (src / "nested" / "data.bin").write_bytes(b"\x00\x01\x02\x03\xfe\xff")

    arc_path = tmp_path / "test.xp3"
    with garex.create_archive(arc_path, src, format="XP3", backend="native") as arc:
        assert arc.read("hello.txt") == b"Hello GarEx v0.2!"
        with arc.open("nested/data.bin") as f:
            assert f.read() == b"\x00\x01\x02\x03\xfe\xff"


def test_extract_all_progress_callback_invoked_once_per_entry(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "one.txt").write_bytes(b"111")
    (src / "two.txt").write_bytes(b"222222")

    arc_path = tmp_path / "prog.rpa"
    out_dir = tmp_path / "out"
    calls: list[tuple[int, int, str]] = []

    with garex.create_archive(arc_path, src, format="RPA", backend="native") as arc:
        def cb(idx: int, total: int, entry: garex.Entry) -> None:
            # Verify the file is already written when callback fires
            assert (out_dir / entry.name).is_file()
            calls.append((idx, total, entry.name))

        arc.extract_all(out_dir, progress_callback=cb)

    assert len(calls) == 2
    assert [c[0] for c in calls] == [1, 2]
    assert all(c[1] == 2 for c in calls)


def test_create_archive_auto_format_selects_native_for_xp3_and_rpa(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_bytes(b"auto format test")

    xp3_path = tmp_path / "auto.xp3"
    with garex.create_archive(xp3_path, src, format="auto", backend="auto") as arc:
        assert arc.format == "XP3"
        assert arc.info.backend == "native"
        assert arc.read("a.txt") == b"auto format test"

    rpa_path = tmp_path / "auto.rpa"
    with garex.create_archive(rpa_path, src, format="auto", backend="auto") as arc:
        assert arc.format == "RPA"
        assert arc.info.backend == "native"
        assert arc.read("a.txt") == b"auto format test"


def test_convert_image_and_audio_respect_native_backend(tmp_path: Path) -> None:
    img = tmp_path / "in.bmp"
    img.write_bytes(b"BM")
    aud = tmp_path / "in.ogg"
    aud.write_bytes(b"OggS")

    with pytest.raises(garex.UnsupportedFormatError):
        garex.convert_image(img, tmp_path / "out.png", backend="native")

    with pytest.raises(garex.UnsupportedFormatError):
        garex.convert_audio(aud, tmp_path / "out.wav", backend="native")


def test_replace_entries_verify_atomic_and_cleanup(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "keep.txt").write_bytes(b"keep me untouched")
    (src / "swap.txt").write_bytes(b"old content")

    orig_arc = tmp_path / "orig.xp3"
    out_arc = tmp_path / "repacked.xp3"
    rep_file = tmp_path / "new_swap.txt"
    rep_file.write_bytes(b"new verified content")

    with garex.create_archive(orig_arc, src, format="XP3", backend="native"):
        pass

    with garex.replace_entries(
        orig_arc,
        out_arc,
        {"swap.txt": rep_file},
        backend="native",
        verify=True,
    ) as repacked:
        assert repacked.read("keep.txt") == b"keep me untouched"
        assert repacked.read("swap.txt") == b"new verified content"

    assert out_arc.is_file()
    leftovers = list(tmp_path.glob("*.tmp*"))
    assert leftovers == []

    # Simulate verification failure via read returning wrong bytes
    fail_out = tmp_path / "fail.xp3"
    orig_read = garex.Archive.read

    def bad_read(self: garex.Archive, entry_or_name: garex.Entry | str) -> bytes:
        return b"CORRUPTED"

    with patch.object(garex.Archive, "read", bad_read):
        with pytest.raises(CorruptArchiveError):
            garex.replace_entries(
                orig_arc,
                fail_out,
                {"swap.txt": rep_file},
                backend="native",
                verify=True,
            )

    assert not fail_out.exists()
    assert list(tmp_path.glob("fail.xp3*.tmp")) == []


def test_ypf_roundtrip_tiny_payload(tmp_path: Path) -> None:
    src = tmp_path / "ypf_src"
    src.mkdir()
    (src / "tiny.bin").write_bytes(b"hi!")  # < 0x20 bytes

    ypf_path = tmp_path / "tiny.ypf"
    fmt = YpfFormat()
    with open(ypf_path, "wb") as out:
        fmt.create(out, ["tiny.bin"], base_dir=src)

    with BinaryReader.open_file(ypf_path) as reader:
        assert fmt.probe(reader) is True
        info, entries = fmt.list_entries(reader, ypf_path)
        assert info.count == 1
        assert entries[0].name == "tiny.bin"
        assert fmt.read_entry(reader, entries[0]) == b"hi!"
