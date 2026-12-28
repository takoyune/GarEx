"""Integration and hardening tests for pure-Python BIN/DXLIB (DxLib v8) format."""

from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from garex.backends.bridge import BridgeBackend
from garex.backends.native import NativeBackend
from garex.backends.native.base import get_native_format
from garex.backends.native.binary import BinaryReader
from garex.backends.native.formats.dxlib_dx8 import (
    CACHE_KEY_HEADER,
    CACHE_KEY_STAGE1_INDEX,
    DEFAULT_KEY,
    DX8_MAGIC,
    DX8_SIGNATURE,
    HEADER_SIZE,
    xor_stage1,
)
from garex.errors import BridgeNotFoundError, CorruptArchiveError, GarexError, UnsupportedFormatError
from garex.models import Entry


def _build_dx8_header(
    *,
    signature: int = DX8_SIGNATURE,
    index_size: int = 16,
    base_offset: int = HEADER_SIZE,
    index_offset: int = HEADER_SIZE,
    file_table: int = 0,
    dir_table: int = 4,
    code_page: int = 932,
) -> bytes:
    """Build a 0x2C-byte DxLib version 8 header."""
    return struct.pack(
        "<IIqqqqi",
        signature,
        index_size,
        base_offset,
        index_offset,
        file_table,
        dir_table,
        code_page,
    )


def _build_dx8_file(
    plain_index: bytes = b"\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f",
    *,
    base_offset: int = HEADER_SIZE,
    file_table: int = 0,
    dir_table: int = 4,
    code_page: int = 932,
) -> bytes:
    """Build a synthetic BIN/DXLIB file with stage-1 XOR-encrypted index."""
    encrypted_index = xor_stage1(plain_index, DEFAULT_KEY, 0)
    header = _build_dx8_header(
        index_size=len(encrypted_index),
        base_offset=base_offset,
        index_offset=HEADER_SIZE,
        file_table=file_table,
        dir_table=dir_table,
        code_page=code_page,
    )
    return header + encrypted_index


def _bridge_available() -> bool:
    try:
        BridgeBackend()
    except BridgeNotFoundError:
        return False
    return True


class TestNativeDxLibDx8:
    """Test suite for DxLib archive version 8 (BIN/DXLIB) native stub format."""

    def test_registry_metadata(self) -> None:
        fmt = get_native_format("BIN/DXLIB")
        assert fmt is not None
        assert fmt.tag == "BIN/DXLIB"
        assert fmt.description == "DxLib archive version 8"
        assert fmt.extensions == ("bin",)
        assert fmt.aliases == ()
        assert fmt.kind == "archive"
        assert fmt.can_write is False

    def test_probe_valid_and_invalid(self, tmp_path: Path) -> None:
        fmt = get_native_format("BIN/DXLIB")
        assert fmt is not None
        backend = NativeBackend()

        valid_file = tmp_path / "valid.bin"
        valid_file.write_bytes(_build_dx8_file())
        with BinaryReader.open_file(valid_file) as reader:
            reader.seek(8)
            assert fmt.probe(reader) is True
            assert reader.tell() == 8
        probed = backend.probe(valid_file)
        assert probed is not None
        assert probed["format"] == "BIN/DXLIB"
        assert probed["backend"] == "native"

        # Invalid signature
        bad_sig = tmp_path / "bad_sig.bin"
        bad_sig.write_bytes(_build_dx8_header(signature=0x00075844) + b"\x00" * 16)
        with BinaryReader.open_file(bad_sig) as reader:
            assert fmt.probe(reader) is False

        # Truncated header (< 0x2C bytes)
        tiny = tmp_path / "tiny.bin"
        tiny.write_bytes(DX8_MAGIC + b"\x00" * 10)
        with BinaryReader.open_file(tiny) as reader:
            assert fmt.probe(reader) is False

        # Random bytes
        rand_file = tmp_path / "random.bin"
        rand_file.write_bytes(os.urandom(128))
        with BinaryReader.open_file(rand_file) as reader:
            assert fmt.probe(reader) is False

    def test_invalid_signature_and_truncated_header_raise(self, tmp_path: Path) -> None:
        fmt = get_native_format("BIN/DXLIB")
        assert fmt is not None

        bad_sig = tmp_path / "bad_sig.bin"
        bad_sig.write_bytes(_build_dx8_header(signature=0xDEADBEEF) + b"\x00" * 16)
        with BinaryReader.open_file(bad_sig) as reader:
            with pytest.raises(CorruptArchiveError, match="signature"):
                fmt.list_entries(reader, bad_sig)

        tiny = tmp_path / "tiny.bin"
        tiny.write_bytes(DX8_MAGIC + b"\x00" * 4)
        with BinaryReader.open_file(tiny) as reader:
            with pytest.raises(CorruptArchiveError, match="truncated"):
                fmt.list_entries(reader, tiny)

    @pytest.mark.parametrize(
        ("label", "header_kwargs", "tail_len", "match"),
        [
            ("zero_index_size", {"index_size": 0}, 16, "index_size"),
            ("base_offset_too_small", {"base_offset": 0x10}, 16, "base_offset"),
            ("base_offset_past_eof", {"base_offset": 0x200}, 16, "base_offset"),
            ("index_offset_negative", {"index_offset": -1}, 16, "index region"),
            ("index_offset_in_header", {"index_offset": 0x20}, 16, "index region"),
            ("index_overflows_eof", {"index_offset": HEADER_SIZE, "index_size": 32}, 16, "index region"),
            ("dir_table_negative", {"dir_table": -1}, 16, "dir_table"),
            ("dir_table_at_index_end", {"dir_table": 16}, 16, "dir_table"),
            ("file_table_negative", {"file_table": -4}, 16, "file_table"),
            ("file_table_past_index_end", {"file_table": 20}, 16, "file_table"),
        ],
    )
    def test_corrupt_bounds_raise(
        self,
        tmp_path: Path,
        label: str,
        header_kwargs: dict[str, int],
        tail_len: int,
        match: str,
    ) -> None:
        fmt = get_native_format("BIN/DXLIB")
        assert fmt is not None

        path = tmp_path / f"{label}.bin"
        path.write_bytes(_build_dx8_header(**header_kwargs) + b"\x00" * tail_len)
        with BinaryReader.open_file(path) as reader:
            with pytest.raises(CorruptArchiveError, match=match):
                fmt.list_entries(reader, path)

    def test_valid_header_decrypts_stage1_caches_and_raises_unsupported(self, tmp_path: Path) -> None:
        fmt = get_native_format("BIN/DXLIB")
        assert fmt is not None

        plain_index = bytes(range(24))
        path = tmp_path / "dx8.bin"
        path.write_bytes(_build_dx8_file(plain_index, file_table=0, dir_table=8, code_page=65001))

        with BinaryReader.open_file(path) as reader:
            with pytest.raises(UnsupportedFormatError, match="ArcDX8.cs"):
                fmt.list_entries(reader, path)

            header = reader.cache[CACHE_KEY_HEADER]
            assert header.signature == DX8_SIGNATURE
            assert header.index_size == len(plain_index)
            assert header.base_offset == HEADER_SIZE
            assert header.index_offset == HEADER_SIZE
            assert header.file_table == 0
            assert header.dir_table == 8
            assert header.code_page == 65001
            assert reader.cache[CACHE_KEY_STAGE1_INDEX] == plain_index

    def test_read_entry_and_create_unsupported(self, tmp_path: Path) -> None:
        fmt = get_native_format("BIN/DXLIB")
        assert fmt is not None

        path = tmp_path / "dx8.bin"
        path.write_bytes(_build_dx8_file())
        dummy_entry = Entry(name="test.dat", type="unknown", offset=HEADER_SIZE, size=4)

        with BinaryReader.open_file(path) as reader:
            with pytest.raises(UnsupportedFormatError, match="ArcDX8.cs"):
                fmt.read_entry(reader, dummy_entry)

        with pytest.raises(NotImplementedError):
            fmt.create(output=None, files=[])  # type: ignore[arg-type]

    def test_xor_stage1_involution(self) -> None:
        sample = b"DxLib v8 stage-1 XOR test payload!"
        enc = xor_stage1(sample, DEFAULT_KEY, 0)
        assert enc != sample
        assert xor_stage1(enc, DEFAULT_KEY, 0) == sample

        with pytest.raises(ValueError, match="empty"):
            xor_stage1(sample, b"")

    @pytest.mark.skipif(not _bridge_available(), reason="garex-bridge not available")
    def test_bridge_parity_cannot_open_stub(self, tmp_path: Path) -> None:
        path = tmp_path / "dx8.bin"
        path.write_bytes(_build_dx8_file())

        bridge = BridgeBackend()
        with pytest.raises(GarexError):
            bridge.list_entries(path)
