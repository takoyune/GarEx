"""Integration, round-trip, and hardening tests for pure-Python Ail DAT/LNK2 decoder."""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

LNK2_MAGIC = b"LNK2"
HEADER_SIZE = 8


def _lzss_compress_literals_and_runs(data: bytes) -> bytes:
    """Encode bytes using Ail's reversed-control-bit LZSS format.

    Emits literals (bit=0) and simple back-references (bit=1) for repeated runs
    so tests exercise both literal and back-reference paths.
    """
    frame_pos = 0xFEE
    frame = bytearray(0x1000)
    frame[:frame_pos] = b"\x20" * frame_pos

    out = bytearray()
    pos = 0
    n = len(data)
    while pos < n:
        ctl_idx = len(out)
        out.append(0)
        ctl = 0
        for bit in range(8):
            if pos >= n:
                break
            # Check for a simple match at the previous frame position (run-length) or space fill
            best_len = 0
            best_off = 0
            # Search a small recent window for matches up to 18 bytes
            max_len = min(18, n - pos)
            if max_len >= 3:
                target = data[pos : pos + max_len]
                # Try matching from 0x000 (pre-filled with 0x20) and recent positions
                candidates = [0]
                for back in range(1, min(64, frame_pos + 1)):
                    candidates.append((frame_pos - back) & 0xFFF)
                for cand in candidates:
                    # Skip overlapping matches that would depend on bytes not yet written
                    dist = (frame_pos - cand) & 0xFFF
                    mlen = 0
                    while mlen < max_len and mlen < dist and frame[(cand + mlen) & 0xFFF] == target[mlen]:
                        mlen += 1
                    if mlen > best_len:
                        best_len = mlen
                        best_off = cand
                        if best_len == 18:
                            break
            if best_len >= 3:
                ctl |= 1 << bit
                lo = best_off & 0xFF
                hi = ((best_off >> 4) & 0xF0) | ((best_len - 3) & 0x0F)
                out.append(lo)
                out.append(hi)
                for i in range(best_len):
                    v = data[pos + i]
                    frame[frame_pos] = v
                    frame_pos = (frame_pos + 1) & 0xFFF
                pos += best_len
            else:
                v = data[pos]
                out.append(v)
                frame[frame_pos] = v
                frame_pos = (frame_pos + 1) & 0xFFF
                pos += 1
        out[ctl_idx] = ctl
    return bytes(out)


def _build_lnk2(slots: list[bytes | None], *, trailing: bytes = b"") -> bytes:
    """Build a synthetic DAT/LNK2 archive from raw slot payloads.

    ``None`` writes a zero-size skipped slot.
    """
    pair_count = (len(slots) + 1) // 2
    slot_count = pair_count * 2
    sizes: list[int] = []
    body = bytearray()
    for slot in slots:
        if slot is None:
            sizes.append(0)
        else:
            sizes.append(len(slot))
            body.extend(slot)
    while len(sizes) < slot_count:
        sizes.append(0)
    header = struct.pack("<4si", LNK2_MAGIC, pair_count)
    index = struct.pack(f"<{slot_count}I", *sizes)
    return header + index + bytes(body) + trailing


class TestNativeLnk2:
    """Test suite for Ail DAT/LNK2 native archive format."""

    def test_registry(self) -> None:
        fmt = get_native_format("DAT/LNK2")
        assert fmt is not None
        assert fmt.tag == "DAT/LNK2"
        assert fmt.extensions == ("dat",)
        assert fmt.aliases == ()
        assert fmt.can_write is True

    def test_probe_invalid_and_random_data(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/LNK2")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.dat"
        rand_file.write_bytes(os.urandom(512))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong signature
        bad_sig = tmp_path / "bad_sig.dat"
        bad_sig.write_bytes(b"LNK1" + struct.pack("<i", 1) + struct.pack("<2I", 8, 0) + b"12345678")
        with BinaryReader.open_file(bad_sig) as reader:
            assert not fmt.probe(reader)

        # Truncated header
        tiny = tmp_path / "tiny.dat"
        tiny.write_bytes(LNK2_MAGIC + b"\x01\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Zero / negative / insane pair count
        for bad_count in (0, -1, 0x20000):
            p = tmp_path / f"bad_cnt_{bad_count}.dat"
            p.write_bytes(struct.pack("<4si", LNK2_MAGIC, bad_count) + b"\x00" * 16)
            with BinaryReader.open_file(p) as reader:
                assert not fmt.probe(reader)

        # Valid archive probes cleanly
        valid = tmp_path / "valid.dat"
        valid.write_bytes(_build_lnk2([b"\x00\x00\x00\x01\x00\x00hello"]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader)
        probe_info = backend.probe(valid)
        assert probe_info is not None
        assert probe_info["format"] == "DAT/LNK2"

    def test_open_list_read_uncompressed_and_lzss(self, tmp_path: Path) -> None:
        raw_text = b"Hello Ail LNK2 world!"
        ogg_data = b"OggS\x00\x02dummy-ogg-stream"
        png_data = b"\x89PNG\r\n\x1a\n" + b"A" * 16 + b"B" * 16 + b"   " * 10
        mpg_data = b"\x00\x00\x01\xba" + b"mpg-payload-data-repeat-" * 4
        tiny_data = b"1234"

        compressed_png = struct.pack("<HI", 1, len(png_data)) + _lzss_compress_literals_and_runs(png_data)
        compressed_mpg = struct.pack("<HI", 1, len(mpg_data)) + _lzss_compress_literals_and_runs(mpg_data)

        arc_path = tmp_path / "sample.dat"
        arc_path.write_bytes(
            _build_lnk2(
                [
                    b"\x00\x00\x00\x01\x00\x00" + raw_text,
                    None,  # skipped slot #1
                    b"\x00\x00\x00\x00" + ogg_data,
                    compressed_png,
                    compressed_mpg,
                    tiny_data,
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "DAT/LNK2"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "sample#00000",
                "sample#00002.ogg",
                "sample#00003.png",
                "sample#00004.mpg",
                "sample#00005",
            ]
            assert entries[1].type == "audio"
            assert entries[2].type == "image"
            assert entries[3].type == "video"
            assert entries[2].size == len(png_data)
            assert entries[2].packed_size is not None

            assert arc.read("sample#00000") == raw_text
            assert arc.read("sample#00002.ogg") == ogg_data
            assert arc.read("sample#00003.png") == png_data
            assert arc.read("sample#00004.mpg") == mpg_data
            assert arc.read("sample#00005") == tiny_data

    def test_skipped_0xffffffff_slot(self, tmp_path: Path) -> None:
        payload = b"\x00\x00\x00\x01\x00\x00payload"
        header = struct.pack("<4si", LNK2_MAGIC, 1)
        index = struct.pack("<2I", 0xFFFFFFFF, len(payload))
        arc_path = tmp_path / "sentinel.dat"
        arc_path.write_bytes(header + index + payload)

        with garex.open_archive(arc_path, backend="native") as arc:
            entries = arc.entries()
            assert [e.name for e in entries] == ["sentinel#00001"]
            assert arc.read("sentinel#00001") == b"payload"

    def test_corrupt_bounds_and_limits_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("DAT/LNK2")
        assert fmt is not None

        # Index extends past EOF
        idx_eof = tmp_path / "idx_eof.dat"
        idx_eof.write_bytes(struct.pack("<4si", LNK2_MAGIC, 10) + b"\x00" * 16)
        with BinaryReader.open_file(idx_eof) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, idx_eof)

        # Entry extends past EOF
        oob = tmp_path / "oob.dat"
        oob.write_bytes(struct.pack("<4si2I", LNK2_MAGIC, 1, 999, 0) + b"tiny")
        with BinaryReader.open_file(oob) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob)

        # All-zero index (no entries)
        empty = tmp_path / "empty.dat"
        empty.write_bytes(struct.pack("<4si2I", LNK2_MAGIC, 1, 0, 0) + b"\x00")
        with BinaryReader.open_file(empty) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, empty)

        # Excessive trailing slack (> 0x80000)
        slack = tmp_path / "slack.dat"
        slack.write_bytes(
            _build_lnk2([b"\x00\x00\x00\x01\x00\x00hi"], trailing=b"\x00" * 0x80001)
        )
        with BinaryReader.open_file(slack) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, slack)

        # Oversized declared LZSS unpacked_size
        bomb_hdr = struct.pack("<HI", 1, 0x30000000) + b"\x00\x00"
        bomb = tmp_path / "bomb.dat"
        bomb.write_bytes(_build_lnk2([bomb_hdr]))
        with BinaryReader.open_file(bomb) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bomb)

    def test_create_roundtrip_sha256(self, tmp_path: Path) -> None:
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        # Odd count (3 files) exercises padding slot + OggS + empty payload + binary
        items = [
            ("a.bin", b"first entry payload\x00\x01\x02"),
            ("b.ogg", b"OggS\x00\x02roundtrip-ogg"),
            ("c.empty", b""),
        ]
        for rel, content in items:
            (src_dir / rel).write_bytes(content)

        out_arc = tmp_path / "created.dat"
        backend = NativeBackend()
        res = backend.create_archive(
            out_arc,
            [rel for rel, _ in items],
            base_dir=src_dir,
            format="DAT/LNK2",
        )
        assert res["format"] == "DAT/LNK2"
        assert res["entries_count"] == len(items)
        assert out_arc.read_bytes()[:4] == LNK2_MAGIC

        with garex.open_archive(out_arc, backend="native") as arc:
            assert arc.format == "DAT/LNK2"
            entries = arc.entries()
            assert len(entries) == len(items)
            for entry, (_rel, expected) in zip(entries, items, strict=True):
                got = arc.read(entry.name)
                assert hashlib.sha256(got).digest() == hashlib.sha256(expected).digest()

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        raw_text = b"bridge parity plain text"
        ogg_data = b"OggS\x00\x02parity-ogg"
        packed_data = b"Ail LZSS parity payload! " * 8
        compressed = struct.pack("<HI", 1, len(packed_data)) + _lzss_compress_literals_and_runs(
            packed_data
        )

        arc_path = tmp_path / "parity.dat"
        arc_path.write_bytes(
            _build_lnk2(
                [
                    b"\x00\x00\x00\x01\x00\x00" + raw_text,
                    b"\x00\x00\x00\x00" + ogg_data,
                    compressed,
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = [native_arc.read(e.name) for e in native_entries]

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "DAT/LNK2"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for be, expected in zip(bridge_entries, native_data, strict=True):
                assert bridge_arc.read(be.name) == expected
