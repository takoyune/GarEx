"""Integration and hardening tests for pure-Python Ivory SG/cOBJ decoder."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

import garex
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.errors import CorruptArchiveError

FSGX_MAGIC = b"fSGX"
COBJ_MAGIC = b"cOBJ"
FSG_MAGIC = b"fSG "


def _make_fsg_frame(body: bytes) -> bytes:
    """Build a synthetic 'fSG ' frame payload whose size field equals total length."""
    total = 8 + len(body)
    return FSG_MAGIC + struct.pack("<I", total) + body


def _make_cobj_chunk(payload: bytes, *, meta: bytes = b"\x00" * 8) -> bytes:
    """Wrap a payload inside a 'cOBJ' chunk (8-byte header + 8-byte meta + payload)."""
    assert len(meta) == 8
    total = 8 + 8 + len(payload)
    return COBJ_MAGIC + struct.pack("<I", total) + meta + payload


def _build_sg_container(
    chunks: list[bytes],
    *,
    header_field: int = 0,
    trailer: bytes = b"",
) -> bytes:
    """Build a synthetic 'fSGX' multi-frame container."""
    return FSGX_MAGIC + struct.pack("<I", header_field) + b"".join(chunks) + trailer


class TestNativeIvorySg:
    """Test suite for Ivory SG/cOBJ native archive format."""

    def test_registry_metadata(self) -> None:
        fmt = get_native_format("SG/cOBJ")
        assert fmt is not None
        assert fmt.tag == "SG/cOBJ"
        assert fmt.extensions == ("sg",)
        assert fmt.aliases == ()
        assert fmt.can_write is False

    def test_probe_invalid_and_valid(self, tmp_path: Path) -> None:
        fmt = get_native_format("SG/cOBJ")
        assert fmt is not None
        backend = NativeBackend()

        # Random bytes
        rand_file = tmp_path / "random.sg"
        rand_file.write_bytes(os.urandom(256))
        with BinaryReader.open_file(rand_file) as reader:
            assert not fmt.probe(reader)
        assert backend.probe(rand_file) is None

        # Wrong magic
        bad_magic = tmp_path / "bad_magic.sg"
        bad_magic.write_bytes(b"NOPE\x00\x00\x00\x00" + _make_cobj_chunk(_make_fsg_frame(b"1234")))
        with BinaryReader.open_file(bad_magic) as reader:
            assert not fmt.probe(reader)

        # Truncated file
        tiny = tmp_path / "tiny.sg"
        tiny.write_bytes(FSGX_MAGIC + b"\x00\x00\x00\x00")
        with BinaryReader.open_file(tiny) as reader:
            assert not fmt.probe(reader)

        # Valid fSGX header with only non-fSG cOBJ chunk
        non_fsg = tmp_path / "non_fsg.sg"
        non_fsg.write_bytes(_build_sg_container([_make_cobj_chunk(b"META" + b"\x00" * 16)]))
        with BinaryReader.open_file(non_fsg) as reader:
            assert not fmt.probe(reader)

        # Valid container passes probe
        valid = tmp_path / "frames.sg"
        valid.write_bytes(_build_sg_container([_make_cobj_chunk(_make_fsg_frame(b"ABCD"))]))
        with BinaryReader.open_file(valid) as reader:
            assert fmt.probe(reader)
        info = backend.probe(valid)
        assert info is not None
        assert info["format"] == "SG/cOBJ"

    def test_open_list_and_read_frames(self, tmp_path: Path) -> None:
        frame0 = _make_fsg_frame(b"frame-zero-payload" * 3)
        non_image = b"CTRL\x04\x00\x00\x00\xAA\xBB\xCC\xDD"
        frame1 = _make_fsg_frame(b"frame-one-data")
        frame2 = _make_fsg_frame(b"\x01\x02\x03\x04")

        arc_path = tmp_path / "sprite_sheet.sg"
        arc_path.write_bytes(
            _build_sg_container(
                [
                    _make_cobj_chunk(frame0),
                    _make_cobj_chunk(non_image),
                    _make_cobj_chunk(frame1),
                    _make_cobj_chunk(frame2),
                ],
                trailer=COBJ_MAGIC + struct.pack("<I", 0),
            )
        )

        with garex.open_archive(arc_path, backend="native") as arc:
            assert arc.format == "SG/cOBJ"
            entries = arc.entries()
            assert [e.name for e in entries] == [
                "sprite_sheet#0",
                "sprite_sheet#1",
                "sprite_sheet#2",
            ]
            assert all(e.type == "image" for e in entries)
            assert arc.read("sprite_sheet#0") == frame0
            assert arc.read("sprite_sheet#1") == frame1
            assert arc.read("sprite_sheet#2") == frame2

    def test_corrupt_headers_and_bounds_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("SG/cOBJ")
        assert fmt is not None

        # Wrong magic on list_entries
        bad_magic = tmp_path / "wrong.sg"
        bad_magic.write_bytes(b"BAD!\x00\x00\x00\x00" + _make_cobj_chunk(_make_fsg_frame(b"x")))
        with BinaryReader.open_file(bad_magic) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, bad_magic)

        # Truncated cOBJ header (only 4..7 bytes left)
        trunc_cobj = tmp_path / "trunc_cobj.sg"
        trunc_cobj.write_bytes(_build_sg_container([_make_cobj_chunk(_make_fsg_frame(b"ok"))], trailer=COBJ_MAGIC + b"\x10"))
        with BinaryReader.open_file(trunc_cobj) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, trunc_cobj)

        # obj_size < 8 (would loop backwards/infinitely without guard)
        small_obj = tmp_path / "small_obj.sg"
        small_obj.write_bytes(_build_sg_container([COBJ_MAGIC + struct.pack("<I", 4) + b"\x00" * 16]))
        with BinaryReader.open_file(small_obj) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, small_obj)

        # obj_size extends past EOF
        oob_obj = tmp_path / "oob_obj.sg"
        oob_obj.write_bytes(_build_sg_container([COBJ_MAGIC + struct.pack("<I", 0x1000) + b"\x00" * 16]))
        with BinaryReader.open_file(oob_obj) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_obj)

        # fSG frame_size exceeds enclosing cOBJ chunk
        oversized_frame = FSG_MAGIC + struct.pack("<I", 0x500) + b"tiny"
        oob_frame = tmp_path / "oob_frame.sg"
        oob_frame.write_bytes(_build_sg_container([_make_cobj_chunk(oversized_frame)]))
        with BinaryReader.open_file(oob_frame) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, oob_frame)

        # No fSG entries at all
        no_entries = tmp_path / "empty.sg"
        no_entries.write_bytes(_build_sg_container([_make_cobj_chunk(b"SKIP" + b"\x00" * 12)]))
        with BinaryReader.open_file(no_entries) as reader:
            with pytest.raises(CorruptArchiveError):
                fmt.list_entries(reader, no_entries)

    @pytest.mark.bridge
    def test_bridge_parity_synthetic(self, tmp_path: Path) -> None:
        from garex.backends.router import get_bridge_backend

        if get_bridge_backend() is None:
            pytest.skip("GARbro bridge backend not available in this environment.")

        frame0 = _make_fsg_frame(b"bridge-frame-0" * 4)
        frame1 = _make_fsg_frame(b"bridge-frame-1")
        arc_path = tmp_path / "parity.sg"
        arc_path.write_bytes(
            _build_sg_container(
                [
                    _make_cobj_chunk(frame0),
                    _make_cobj_chunk(b"SKIP" + b"\x00" * 12),
                    _make_cobj_chunk(frame1),
                ]
            )
        )

        with garex.open_archive(arc_path, backend="native") as native_arc:
            native_entries = native_arc.entries()
            native_data = {e.name: native_arc.read(e.name) for e in native_entries}

        with garex.open_archive(arc_path, backend="bridge") as bridge_arc:
            assert bridge_arc.format == "SG/cOBJ"
            bridge_entries = bridge_arc.entries()
            assert len(bridge_entries) == len(native_entries)
            for ne, be in zip(native_entries, bridge_entries, strict=True):
                assert be.name == ne.name
                assert bridge_arc.read(be.name) == native_data[ne.name]
