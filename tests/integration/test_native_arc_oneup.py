"""Integration and unit tests for pure-Python One-up ARC/ONE-UP (.arc) decoder & creator."""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.arc_oneup import OneUpArcFormat
from garex.errors import CorruptArchiveError
from garex.models import Entry


@pytest.fixture
def oneup_format() -> OneUpArcFormat:
    return OneUpArcFormat()


def _build_oneup(
    entries: list[tuple[str, bytes]],
    *,
    magic: bytes = b"\x00ARC",
    data_offset_override: int | None = None,
    count_override: int | None = None,
) -> bytes:
    """Helper to build a synthetic One-up ARC/ONE-UP archive buffer."""
    encoded_entries = [(name.encode("utf-16-le"), data) for name, data in entries]
    index_size = sum(4 + len(name_b) + 4 for name_b, _ in encoded_entries)
    data_offset = (0x0C + index_size) if data_offset_override is None else data_offset_override
    count = len(entries) if count_override is None else count_override

    buf = bytearray()
    buf.extend(struct.pack("<4sIi", magic, data_offset, count))
    for name_b, data in encoded_entries:
        buf.extend(struct.pack("<I", len(name_b)))
        buf.extend(name_b)
        buf.extend(struct.pack("<I", len(data)))
    for _, data in encoded_entries:
        buf.extend(data)
    return bytes(buf)


class TestNativeOneUpArc:
    """Test suite for One-up ARC/ONE-UP native format."""

    def test_registration_and_aliases(self):
        fmt_primary = get_native_format("ARC/ONE-UP")
        fmt_alias1 = get_native_format("ONE-UP")
        fmt_alias2 = get_native_format("ONEUP")
        assert fmt_primary is not None
        assert fmt_primary is fmt_alias1
        assert fmt_primary is fmt_alias2
        assert fmt_primary.can_write is True
        assert "arc" in fmt_primary.extensions
        assert "ONE-UP" in fmt_primary.aliases
        assert "ONEUP" in fmt_primary.aliases

    def test_probe_valid_and_invalid(self, oneup_format: OneUpArcFormat):
        valid = _build_oneup([("subdir/test.txt", b"hello")])
        with BinaryReader(valid, name="valid.arc") as reader:
            assert oneup_format.probe(reader) is True

        # Too short
        with BinaryReader(b"\x00ARC\x10\x00\x00\x00", name="short.arc") as reader:
            assert oneup_format.probe(reader) is False

        # Wrong magic
        with BinaryReader(_build_oneup([("a.txt", b"1")], magic=b"\x01ARC"), name="badmagic.arc") as reader:
            assert oneup_format.probe(reader) is False

        # Zero count
        zero_count = struct.pack("<4sIi", b"\x00ARC", 0x0C, 0) + b"\x00" * 16
        with BinaryReader(zero_count, name="zero.arc") as reader:
            assert oneup_format.probe(reader) is False

        # Negative count
        neg_count = struct.pack("<4sIi", b"\x00ARC", 0x10, -1) + b"\x00" * 16
        with BinaryReader(neg_count, name="neg.arc") as reader:
            assert oneup_format.probe(reader) is False

        # Huge insane count
        huge_count = struct.pack("<4sIi", b"\x00ARC", 0x10, 0x50000) + b"\x00" * 16
        with BinaryReader(huge_count, name="huge.arc") as reader:
            assert oneup_format.probe(reader) is False

        # data_offset < 0x0C
        bad_off = _build_oneup([("a.txt", b"1")], data_offset_override=0x08)
        with BinaryReader(bad_off, name="badoff.arc") as reader:
            assert oneup_format.probe(reader) is False

        # data_offset >= file size
        oob_off = struct.pack("<4sIi", b"\x00ARC", 0x100, 1) + b"\x00" * 16
        with BinaryReader(oob_off, name="ooboff.arc") as reader:
            assert oneup_format.probe(reader) is False

        # Oversized name_length (> 0x400)
        bad_name_len = struct.pack("<4sIiI", b"\x00ARC", 0x18, 1, 0x402) + b"\x00" * 32
        with BinaryReader(bad_name_len, name="biglen.arc") as reader:
            assert oneup_format.probe(reader) is False

        # Odd name_length (invalid UTF-16LE)
        odd_name_len = struct.pack("<4sIiI", b"\x00ARC", 0x20, 1, 5) + b"abcde" + struct.pack("<I", 4) + b"1234"
        with BinaryReader(odd_name_len, name="oddlen.arc") as reader:
            assert oneup_format.probe(reader) is False

        # First entry payload exceeds file size
        trunc_payload = _build_oneup([("a.txt", b"123456")])[:-2]
        with BinaryReader(trunc_payload, name="trunc.arc") as reader:
            assert oneup_format.probe(reader) is False

        # Index record runs past data_offset
        overlap = _build_oneup([("longname.txt", b"1234")], data_offset_override=0x14)
        with BinaryReader(overlap, name="overlap.arc") as reader:
            assert oneup_format.probe(reader) is False

    def test_list_entries_corrupt_raises(self, oneup_format: OneUpArcFormat):
        # Truncated header
        with BinaryReader(b"\x00ARC\x0C\x00", name="short.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                oneup_format.list_entries(reader, Path("short.arc"))

        # Wrong magic
        with BinaryReader(b"NOPE" + b"\x00" * 32, name="bad.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                oneup_format.list_entries(reader, Path("bad.arc"))

        # Zero count
        with BinaryReader(struct.pack("<4sIi", b"\x00ARC", 0x10, 0) + b"\x00" * 16, name="zero.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                oneup_format.list_entries(reader, Path("zero.arc"))

        # Odd UTF-16LE name length
        odd = struct.pack("<4sIiI", b"\x00ARC", 0x20, 1, 3) + b"abc" + struct.pack("<I", 1) + b"x"
        with BinaryReader(odd, name="odd.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                oneup_format.list_entries(reader, Path("odd.arc"))

        # Second entry exceeds archive size
        buf = bytearray(_build_oneup([("ok.txt", b"1234"), ("bad.txt", b"5678")]))
        buf = buf[:-1]
        with BinaryReader(bytes(buf), name="oob2.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                oneup_format.list_entries(reader, Path("oob2.arc"))

    def test_read_entry_bounds_checks(self, oneup_format: OneUpArcFormat):
        data = _build_oneup([("a.bin", b"abcdef")])
        with BinaryReader(data, name="a.arc") as reader:
            with pytest.raises(CorruptArchiveError):
                oneup_format.read_entry(reader, Entry(name="bad", size=10, offset=len(data) - 2))
            with pytest.raises(CorruptArchiveError):
                oneup_format.read_entry(reader, Entry(name="neg", size=-1, offset=0))
            with pytest.raises(CorruptArchiveError):
                oneup_format.read_entry(reader, Entry(name="negoff", size=1, offset=-1))

    def test_unicode_and_hierarchical_paths(self, oneup_format: OneUpArcFormat):
        data = _build_oneup([
            ("bg/部屋01.png", b"\x89PNG\r\n\x1a\n"),
            ("voice/セリフ.wav", b"RIFFWAVE"),
            ("script/main.txt", b"hello"),
        ])
        with BinaryReader(data, name="unicode.arc") as reader:
            assert oneup_format.probe(reader) is True
            info, entries = oneup_format.list_entries(reader, Path("unicode.arc"))
            assert info.format == "ARC/ONE-UP"
            assert info.count == 3
            by_name = {e.name: e for e in entries}
            assert by_name["bg/部屋01.png"].type == "image"
            assert by_name["voice/セリフ.wav"].type == "audio"
            assert by_name["script/main.txt"].type == "script"
            assert oneup_format.read_entry(reader, by_name["bg/部屋01.png"]) == b"\x89PNG\r\n\x1a\n"
            assert oneup_format.read_entry(reader, by_name["voice/セリフ.wav"]) == b"RIFFWAVE"

    def test_create_rejects_empty_and_overlong_name(self, tmp_path: Path, oneup_format: OneUpArcFormat):
        with pytest.raises(ValueError):
            oneup_format.create(io.BytesIO(), [], base_dir=tmp_path)

        # 513 UTF-16LE chars = 1026 bytes > 0x400
        long_name = "a" * 513 + ".txt"
        (tmp_path / "short.txt").write_bytes(b"data")
        with pytest.raises((ValueError, OSError)):
            oneup_format.create(io.BytesIO(), [long_name], base_dir=tmp_path)

    def test_create_and_read_roundtrip(self, tmp_path: Path, oneup_format: OneUpArcFormat):
        """Test creating an ARC/ONE-UP archive via garex API and extracting all entries."""
        src_dir = tmp_path / "src"
        (src_dir / "bg").mkdir(parents=True)
        (src_dir / "voice").mkdir(parents=True)

        files = {
            "script.txt": b"One-up script data",
            "voice/v01.wav": b"RIFF" + bytes(range(64)),
            "empty.bin": b"",
            "bg/cg01.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
        }
        for rel_name, content in files.items():
            (src_dir / rel_name).write_bytes(content)

        arc_path = tmp_path / "data.arc"
        garex.create_archive(
            arc_path,
            list(files.keys()),
            base_dir=src_dir,
            format="ARC/ONE-UP",
            backend="native",
        )
        assert arc_path.is_file()

        with BinaryReader.open_file(arc_path) as reader:
            assert oneup_format.probe(reader) is True

        native_arc = garex.open_archive(arc_path, backend="native")
        assert native_arc.format == "ARC/ONE-UP"
        entries = native_arc.entries()
        assert len(entries) == len(files)
        assert {e.name.replace("\\", "/") for e in entries} == set(files.keys())

        dest_dir = tmp_path / "out"
        native_arc.extract_all(dest_dir)
        for rel_name, expected in files.items():
            assert (dest_dir / rel_name).read_bytes() == expected

    @pytest.mark.bridge
    def test_bridge_parity_roundtrip(self, tmp_path: Path):
        """Verify byte-for-byte parity between native and GARbro bridge when available."""
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge assemblies not available.")

        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "hello.txt").write_bytes(b"Hello from One-up ARC!")
        (src_dir / "tone.wav").write_bytes(b"RIFF" + b"\x01\x02\x03\x04" * 8)

        arc_path = tmp_path / "parity.arc"
        garex.create_archive(
            arc_path,
            ["hello.txt", "tone.wav"],
            base_dir=src_dir,
            format="ARC/ONE-UP",
            backend="native",
        )

        bridge_arc = garex.open_archive(arc_path, backend="bridge")
        assert bridge_arc.format == "ARC/ONE-UP"
        b_dest = tmp_path / "bridge_out"
        bridge_arc.extract_all(b_dest)
        assert (b_dest / "hello.txt").read_bytes() == (src_dir / "hello.txt").read_bytes()
        assert (b_dest / "tone.wav").read_bytes() == (src_dir / "tone.wav").read_bytes()
