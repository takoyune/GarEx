"""LiveMaker resource archive (DAT/vf) format implementation (Pure Python).

Reference:
- Upstream C# implementation: https://github.com/morkt/GARbro/blob/master/ArcFormats/LiveMaker/ArcVF.cs
- Specification: docs/formats/DAT_VF.md
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import ClassVar

from garex.backends.native.base import NativeFormat, register_format
from garex.backends.native.binary import BinaryReader, safe_zlib_decompress
from garex.errors import CorruptArchiveError
from garex.models import ArchiveInfo, Entry

_VF_MAGIC = b"vff\x00"
_HEADER_SIZE = 0x0A
_NAME_SEED = 0x75D6EE39
_SCRAMBLE_XOR = 0xF8EA
_MAX_ENTRY_COUNT = 0x40000
_MAX_NAME_LENGTH = 0x100
_CACHE_KEY_FLAGS = "livemaker_vf_entry_flags"


def _i32(value: int) -> int:
    """Convert an unsigned 32-bit integer to signed 32-bit (matching C# (int) cast)."""
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


def _detect_type(name: str) -> str:
    ext = Path(name.replace("\\", "/")).suffix.lstrip(".").lower()
    if ext in ("gal", "bmp", "png", "jpg", "jpeg", "tga", "gif"):
        return "image"
    if ext in ("wav", "ogg", "mp3", "mid", "midi", "wma"):
        return "audio"
    if ext in ("lsb", "lns", "txt", "ini", "xml", "csv"):
        return "script"
    return "unknown"


class TpRandom:
    """LiveMaker multiplicative linear generator used for index decryption."""

    def __init__(self, seed: int) -> None:
        self._seed = seed & 0xFFFFFFFF
        self._current = 0

    def get_rand32(self) -> int:
        self._current = (self._current + ((self._current << 2) & 0xFFFFFFFF)) & 0xFFFFFFFF
        self._current = (self._current + self._seed) & 0xFFFFFFFF
        return self._current

    def reset(self) -> None:
        self._current = 0


class TpScramble:
    """LiveMaker MWC/xorshift PRNG used for chunk reshuffling."""

    _FACTOR_A = 2111111111
    _FACTOR_B = 1492
    _FACTOR_C = 1776
    _FACTOR_D = 5115

    def __init__(self, seed: int) -> None:
        self._state = [0] * 5
        self.init(seed)

    def init(self, seed: int) -> None:
        h = (seed & 0xFFFFFFFF) if (seed & 0xFFFFFFFF) != 0 else 0xFFFFFFFF
        for i in range(5):
            h = (h ^ ((h << 13) & 0xFFFFFFFF)) & 0xFFFFFFFF
            h = (h ^ (h >> 17)) & 0xFFFFFFFF
            h = (h ^ ((h << 5) & 0xFFFFFFFF)) & 0xFFFFFFFF
            self._state[i] = h
        for _ in range(19):
            self.get_uint32()

    def get_uint32(self) -> int:
        s = self._state
        v = (
            self._FACTOR_A * s[3]
            + self._FACTOR_B * s[2]
            + self._FACTOR_C * s[1]
            + self._FACTOR_D * s[0]
            + s[4]
        ) & 0xFFFFFFFFFFFFFFFF
        s[3] = s[2]
        s[2] = s[1]
        s[1] = s[0]
        s[4] = (v >> 32) & 0xFFFFFFFF
        s[0] = v & 0xFFFFFFFF
        return s[0]

    def get_double(self) -> float:
        return float(self.get_uint32()) / 0x100000000

    def get_int32(self, first: int, last: int) -> int:
        num = self.get_double()
        return first + int(num * (last - first + 1))


def random_sequence(count: int, seed: int) -> list[int]:
    """Generate the inverse permutation table for scrambled LiveMaker chunks."""
    if count <= 0:
        raise CorruptArchiveError(f"Invalid LiveMaker scramble chunk count: {count}")
    tp = TpScramble(seed)
    order = list(range(count))
    seq = [0] * count
    i = 0
    while len(order) > 1:
        n = tp.get_int32(0, len(order) - 2)
        seq[order[n]] = i
        del order[n]
        i += 1
    seq[order[0]] = count - 1
    return seq


def reshuffle_stream(data: bytes) -> bytes:
    """Descramble a LiveMaker chunk-shuffled entry buffer."""
    if len(data) <= 8:
        return b""
    chunk_size, raw_seed = struct.unpack_from("<iI", data, 0)
    if chunk_size <= 0:
        raise CorruptArchiveError(f"Invalid LiveMaker scramble chunk size: {chunk_size}")
    seed = (raw_seed ^ _SCRAMBLE_XOR) & 0xFFFFFFFF
    payload = data[8:]
    input_length = len(payload)
    output = bytearray(input_length)
    count = (input_length - 1) // chunk_size + 1
    dst = 0
    for src_chunk in random_sequence(count, seed):
        position = src_chunk * chunk_size
        if position < 0 or position >= input_length:
            raise CorruptArchiveError(
                f"Scrambled chunk position {position} out of bounds (payload size {input_length})"
            )
        length = min(chunk_size, input_length - position)
        output[dst : dst + length] = payload[position : position + length]
        dst += length
    return bytes(output)


def _find_pe_overlay_offset(reader: BinaryReader) -> int | None:
    """Return the PE overlay start offset for a self-extracting .exe, or None if invalid."""
    if reader.length < 0x40:
        return None
    reader.seek(0)
    if reader.read_exact(2) != b"MZ":
        return None
    reader.seek(0x3C)
    pe_offset = reader.read_u32()
    if pe_offset + 24 > reader.length:
        return None
    reader.seek(pe_offset)
    if reader.read_exact(4) != b"PE\x00\x00":
        return None
    reader.read_u16()  # Machine
    num_sections = reader.read_u16()
    reader.seek(pe_offset + 20)
    size_of_opt_header = reader.read_u16()
    section_table_offset = pe_offset + 24 + size_of_opt_header
    if section_table_offset + num_sections * 40 > reader.length:
        return None

    max_end = 0
    for i in range(num_sections):
        reader.seek(section_table_offset + i * 40 + 16)
        raw_size = reader.read_u32()
        raw_ptr = reader.read_u32()
        end = raw_ptr + raw_size
        if end > max_end:
            max_end = end

    if max_end <= 0 or max_end >= reader.length:
        return None
    return max_end


def _companion_ext_path(reader: BinaryReader, fallback_path: Path | None = None) -> Path | None:
    """Locate a companion .ext index file using public reader.stream_name."""
    source_name = reader.stream_name
    if source_name:
        base_path = Path(source_name)
    elif fallback_path is not None:
        base_path = fallback_path
    else:
        return None
    ext_path = base_path.with_suffix(".ext")
    if ext_path.is_file():
        return ext_path
    return None


def _decrypt_name(raw_name: bytes, rnd: TpRandom) -> str:
    buf = bytearray(raw_name)
    for i in range(len(buf)):
        buf[i] ^= rnd.get_rand32() & 0xFF
    return buf.decode("cp932", errors="replace")


@register_format
class LiveMakerVfFormat(NativeFormat):
    """LiveMaker resource archive (.dat / .exe with optional .ext index)."""

    tag: ClassVar[str] = "DAT/vf"
    description: ClassVar[str] = "LiveMaker resource archive"
    extensions: ClassVar[tuple[str, ...]] = ("dat", "exe")
    aliases: ClassVar[tuple[str, ...]] = ("VF", "LIVEMAKER", "LIVEMAKER/VF")
    can_write: ClassVar[bool] = False

    def _validate_header(self, reader: BinaryReader, base_offset: int) -> int | None:
        if base_offset < 0 or base_offset + _HEADER_SIZE > reader.length:
            return None
        reader.seek(base_offset)
        if reader.read_exact(4) != _VF_MAGIC:
            return None
        reader.seek(base_offset + 6)
        count = reader.read_i32()
        if count <= 0 or count > _MAX_ENTRY_COUNT:
            return None
        # Minimum possible index body: count * (4+1 name) + (count+1)*8 offsets + count flags
        min_index_size = count * 5 + (count + 1) * 8 + count
        if base_offset + _HEADER_SIZE + min_index_size > reader.length:
            return None
        return count

    def probe(self, reader: BinaryReader) -> bool:
        """Probe stream for LiveMaker 'vff\\0' header, PE overlay, or companion .ext."""
        if reader.length < 4:
            return False

        stream_name = reader.stream_name or reader.name
        ext = Path(stream_name).suffix.lower() if stream_name else ""
        if ext not in (".dat", ".exe"):
            return False

        try:
            reader.seek(0)
            sig = reader.read_u32()

            if ext == ".exe" and (sig & 0xFFFF) == 0x5A4D:
                overlay = _find_pe_overlay_offset(reader)
                if overlay is None:
                    return False
                return self._validate_header(reader, overlay) is not None

            if ext == ".dat":
                if sig == 0x00666676:
                    return self._validate_header(reader, 0) is not None
                ext_path = _companion_ext_path(reader)
                if ext_path is not None:
                    with BinaryReader.open_file(ext_path) as ext_reader:
                        return self._validate_header(ext_reader, 0) is not None
            return False
        except Exception:
            return False

    def _read_index(
        self,
        index_reader: BinaryReader,
        base_offset: int,
        count: int,
        data_max_offset: int,
        arc_name: str,
    ) -> tuple[list[Entry], dict[tuple[str, int, int], tuple[bool, bool]]]:
        index_offset = base_offset + _HEADER_SIZE
        rnd = TpRandom(_NAME_SEED)
        names: list[str] = []

        for i in range(count):
            if index_offset + 4 > index_reader.length:
                raise CorruptArchiveError(
                    f"Truncated name length at entry {i} in LiveMaker VF archive '{arc_name}'"
                )
            index_reader.seek(index_offset)
            name_length = index_reader.read_u32()
            index_offset += 4

            if name_length == 0 or name_length > _MAX_NAME_LENGTH:
                raise CorruptArchiveError(
                    f"Invalid name length {name_length} at entry {i} in LiveMaker VF archive '{arc_name}'"
                )
            if index_offset + name_length > index_reader.length:
                raise CorruptArchiveError(
                    f"Truncated name at entry {i} in LiveMaker VF archive '{arc_name}'"
                )
            raw_name = index_reader.read_exact(name_length)
            index_offset += name_length
            names.append(_decrypt_name(raw_name, rnd))

        offsets_table_size = (count + 1) * 8
        flags_table_size = count
        if index_offset + offsets_table_size + flags_table_size > index_reader.length:
            raise CorruptArchiveError(
                f"Truncated offset/flags table in LiveMaker VF archive '{arc_name}'"
            )

        rnd.reset()
        index_reader.seek(index_offset)
        prev_offset = base_offset + (index_reader.read_i64() ^ _i32(rnd.get_rand32()))
        entries: list[Entry] = []

        for name in names:
            next_offset = base_offset + (index_reader.read_i64() ^ _i32(rnd.get_rand32()))
            size = next_offset - prev_offset
            if prev_offset < 0 or size < 0 or (data_max_offset >= 0 and prev_offset + size > data_max_offset):
                raise CorruptArchiveError(
                    f"Entry '{name}' ({prev_offset}+{size}) out of bounds in LiveMaker VF archive '{arc_name}' "
                    f"(archive size {data_max_offset})"
                )
            entries.append(
                Entry(
                    name=name,
                    size=size,
                    packed_size=size,
                    offset=prev_offset,
                    type=_detect_type(name),
                )
            )
            prev_offset = next_offset

        flags_map: dict[tuple[str, int, int], tuple[bool, bool]] = {}
        for entry in entries:
            flag = index_reader.read_u8()
            is_packed = flag == 0 or flag == 3
            is_scrambled = flag == 2 or flag == 3
            flags_map[(entry.name, entry.offset, entry.size)] = (is_packed, is_scrambled)

        return entries, flags_map

    def list_entries(self, reader: BinaryReader, path: Path) -> tuple[ArchiveInfo, list[Entry]]:
        """Parse LiveMaker VF directory index (inline, PE overlay, or companion .ext)."""
        if reader.length < 4:
            raise CorruptArchiveError(f"LiveMaker VF archive '{path.name}' is truncated ({reader.length} bytes)")

        ext = path.suffix.lower()
        reader.seek(0)
        sig = reader.read_u32()

        if ext == ".exe" and (sig & 0xFFFF) == 0x5A4D:
            overlay = _find_pe_overlay_offset(reader)
            if overlay is None:
                raise CorruptArchiveError(f"Unable to locate PE overlay in LiveMaker SFX '{path.name}'")
            count = self._validate_header(reader, overlay)
            if count is None:
                raise CorruptArchiveError(f"Invalid LiveMaker VF header at overlay 0x{overlay:X} in '{path.name}'")
            entries, flags_map = self._read_index(reader, overlay, count, reader.length, path.name)
        elif ext == ".dat":
            if sig == 0x00666676:
                count = self._validate_header(reader, 0)
                if count is None:
                    raise CorruptArchiveError(f"Invalid LiveMaker VF header in '{path.name}'")
                entries, flags_map = self._read_index(reader, 0, count, reader.length, path.name)
            else:
                ext_path = _companion_ext_path(reader, fallback_path=path)
                if ext_path is None:
                    raise CorruptArchiveError(
                        f"Missing 'vff\\0' header and companion .ext index for '{path.name}'"
                    )
                with BinaryReader.open_file(ext_path) as ext_reader:
                    count = self._validate_header(ext_reader, 0)
                    if count is None:
                        raise CorruptArchiveError(
                            f"Invalid LiveMaker VF header in companion index '{ext_path.name}'"
                        )
                    entries, flags_map = self._read_index(ext_reader, 0, count, reader.length, path.name)
        else:
            raise CorruptArchiveError(f"Unsupported extension '{ext}' for LiveMaker VF archive '{path.name}'")

        reader.cache[_CACHE_KEY_FLAGS] = flags_map

        info = ArchiveInfo(
            format=self.tag,
            description=self.description,
            count=len(entries),
            backend="native",
        )
        return info, entries

    def read_entry(self, reader: BinaryReader, entry: Entry) -> bytes:
        """Read, optionally descramble, and optionally zlib-decompress an entry."""
        if entry.offset < 0 or entry.size < 0:
            raise CorruptArchiveError(
                f"Invalid negative offset/size for entry '{entry.name}': {entry.offset}/{entry.size}"
            )
        if reader.length >= 0 and entry.offset + entry.size > reader.length:
            raise CorruptArchiveError(
                f"Entry '{entry.name}' ({entry.offset}+{entry.size}) exceeds archive size ({reader.length})"
            )

        flags_map = reader.cache.get(_CACHE_KEY_FLAGS, {})
        is_packed, is_scrambled = flags_map.get((entry.name, entry.offset, entry.size), (False, False))

        if entry.size == 0:
            return b"" if not is_packed else safe_zlib_decompress(b"")

        reader.seek(entry.offset)
        data = reader.read_exact(entry.size)

        if is_scrambled:
            if len(data) <= 8:
                return b""
            data = reshuffle_stream(data)

        if is_packed:
            data = safe_zlib_decompress(data)

        return data
