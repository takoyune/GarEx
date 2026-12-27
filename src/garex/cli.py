"""Command line interface for garex."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import garex


def _error_hint(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "Verify the file path exists and is readable."
    if isinstance(exc, KeyError):
        return "Run 'garex list <archive> --json' to inspect available entry names."
    if isinstance(exc, garex.EncryptedArchiveError):
        return "This archive is encrypted and requires a decryption key or scheme."
    if isinstance(exc, garex.BridgeNotFoundError):
        return "Use '--backend native' for cross-platform formats or build/fetch the Windows bridge."
    if isinstance(exc, garex.UnsupportedFormatError):
        return "Run 'garex formats --json' to see supported archive formats."
    if isinstance(exc, garex.CorruptArchiveError):
        return "The archive may be truncated, corrupted, or use an unsupported variant."
    return "Check command arguments and try again with --help."


def _emit_error(exc: Exception, *, as_json: bool, code: str | None = None) -> None:
    if as_json:
        payload = {
            "error": True,
            "error_code": code or type(exc).__name__,
            "message": str(exc),
            "hint": _error_hint(exc),
        }
        sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")
    else:
        prefix = "Error" if isinstance(exc, (garex.GarexError, FileNotFoundError, KeyError)) else "Unexpected error"
        sys.stderr.write(f"{prefix}: {exc}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="garex",
        description="Visual novel archive browser, extractor, and converter (GARbro port).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {garex.__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # probe subcommand
    probe_parser = subparsers.add_parser("probe", help="Probe an archive and identify its format.")
    probe_parser.add_argument("archive", type=str, help="Path to archive file.")
    probe_parser.add_argument(
        "--backend",
        choices=["auto", "bridge", "native"],
        default="auto",
        help="Backend to use (default: auto).",
    )
    probe_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output.",
    )

    # list subcommand
    list_parser = subparsers.add_parser("list", help="List files inside an archive.")
    list_parser.add_argument("archive", type=str, help="Path to archive file.")
    list_parser.add_argument(
        "--backend",
        choices=["auto", "bridge", "native"],
        default="auto",
        help="Backend to use (default: auto).",
    )
    list_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output.",
    )

    # formats subcommand
    formats_parser = subparsers.add_parser("formats", help="List all supported resource formats.")
    formats_parser.add_argument(
        "--kind",
        choices=["all", "archive", "image", "audio", "script"],
        default="all",
        help="Filter formats by kind (default: all).",
    )
    formats_parser.add_argument(
        "--backend",
        choices=["auto", "bridge", "native"],
        default="auto",
        help="Backend to query (default: auto).",
    )
    formats_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON output.",
    )

    # extract subcommand
    extract_parser = subparsers.add_parser("extract", help="Extract files from an archive.")
    extract_parser.add_argument("archive", type=str, help="Path to archive file.")
    extract_parser.add_argument(
        "-o", "--output",
        type=str,
        default=".",
        help="Destination directory for extracted files (default: current directory).",
    )
    extract_parser.add_argument(
        "--entry",
        type=str,
        default=None,
        help="Extract only the specified single entry instead of all entries.",
    )
    extract_parser.add_argument(
        "--convert",
        action="store_true",
        help="Automatically convert extracted images and audio to standard formats.",
    )
    extract_parser.add_argument(
        "--image-format",
        type=str,
        default="png",
        help="Target format for image conversion (default: png).",
    )
    extract_parser.add_argument(
        "--audio-format",
        type=str,
        default="wav",
        help="Target format for audio conversion (default: wav).",
    )
    extract_parser.add_argument(
        "--backend",
        choices=["auto", "bridge", "native"],
        default="auto",
        help="Backend to use (default: auto).",
    )

    # convert subcommand
    convert_parser = subparsers.add_parser("convert", help="Convert visual novel image or audio file.")
    convert_parser.add_argument("source", type=str, help="Path to source image or audio file.")
    convert_parser.add_argument(
        "-o", "--output",
        type=str,
        required=True,
        help="Path for converted output file.",
    )
    convert_parser.add_argument(
        "--format",
        type=str,
        default=None,
        help="Target format (default: deduced from output extension or 'png'/'wav').",
    )
    convert_parser.add_argument(
        "--type",
        choices=["auto", "image", "audio"],
        default="auto",
        help="Resource type (default: auto).",
    )
    convert_parser.add_argument(
        "--backend",
        choices=["auto", "bridge", "native"],
        default="auto",
        help="Backend to use (default: auto).",
    )

    # create subcommand
    create_parser = subparsers.add_parser("create", help="Create or repack an archive.")
    create_parser.add_argument("archive", type=str, help="Destination archive path.")
    create_parser.add_argument("inputs", nargs="+", type=str, help="Files or directory to include in the archive.")
    create_parser.add_argument(
        "--format",
        type=str,
        default="auto",
        help="Target archive format tag (e.g. ZIP, RPA, XP3; default: auto).",
    )
    create_parser.add_argument(
        "--base-dir",
        type=str,
        default=None,
        help="Base directory for relative file paths.",
    )
    create_parser.add_argument(
        "--backend",
        choices=["auto", "bridge", "native"],
        default="auto",
        help="Backend to use (default: auto).",
    )

    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json", False))

    try:
        if args.command == "probe":
            return cmd_probe(args.archive, backend=args.backend, as_json=as_json)
        if args.command == "list":
            return cmd_list(args.archive, backend=args.backend, as_json=as_json)
        if args.command == "formats":
            return cmd_formats(kind=args.kind, backend=args.backend, as_json=as_json)
        if args.command == "extract":
            return cmd_extract(
                args.archive,
                output=args.output,
                entry=args.entry,
                convert=args.convert,
                image_format=args.image_format,
                audio_format=args.audio_format,
                backend=args.backend,
            )
        if args.command == "convert":
            return cmd_convert(
                args.source,
                args.output,
                fmt=args.format,
                res_type=args.type,
                backend=args.backend,
            )
        if args.command == "create":
            return cmd_create(
                args.archive,
                inputs=args.inputs,
                fmt=args.format,
                base_dir=args.base_dir,
                backend=args.backend,
            )
    except (garex.GarexError, FileNotFoundError, KeyError) as ex:
        _emit_error(ex, as_json=as_json)
        return 1
    except Exception as ex:
        _emit_error(ex, as_json=as_json)
        return 2

    return 0


def cmd_probe(archive_path: str, backend: str = "auto", as_json: bool = False) -> int:
    path = Path(archive_path)
    with garex.open_archive(path, backend=backend) as arc:  # type: ignore[arg-type]
        payload: dict[str, Any] = {
            "recognized": True,
            "path": str(arc.path),
            "format": arc.format,
            "description": arc.description,
            "backend": arc.info.backend,
            "entries_count": len(arc),
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"Archive:     {arc.path.name}")
            print(f"Format:      {arc.format} ({arc.description})")
            print(f"Backend:     {arc.info.backend}")
            print(f"Entries:     {len(arc)}")
    return 0


def cmd_extract(
    archive_path: str,
    output: str = ".",
    entry: str | None = None,
    convert: bool = False,
    image_format: str = "png",
    audio_format: str = "wav",
    backend: str = "auto",
) -> int:
    path = Path(archive_path)
    dest = Path(output)
    with garex.open_archive(path, backend=backend) as arc:  # type: ignore[arg-type]
        if entry:
            print(f"Extracting '{entry}' from {arc.path.name} to {dest} (convert={convert})...")
            target = arc.extract(
                entry,
                destination=dest,
                convert=convert,
                image_format=image_format,
                audio_format=audio_format,
            )
            print(f"Extracted: {target}")
        else:
            print(f"Extracting {len(arc)} entries from {arc.path.name} to {dest} (convert={convert})...")

            def progress(current: int, total: int, e: garex.models.Entry) -> None:
                print(f"  [{current}/{total}] {e.name} ({e.size} bytes)")

            arc.extract_all(
                destination=dest,
                convert=convert,
                image_format=image_format,
                audio_format=audio_format,
                progress_callback=progress,
            )
            print("Extraction complete.")

    return 0


def cmd_convert(
    source_path: str,
    output_path: str,
    fmt: str | None = None,
    res_type: str = "auto",
    backend: str = "auto",
) -> int:
    src = Path(source_path)
    dest = Path(output_path)
    out_ext = dest.suffix.lower().lstrip(".")

    is_audio = res_type == "audio" or out_ext in ("wav", "pmw")
    if res_type == "auto":
        if out_ext in ("wav", "pmw"):
            is_audio = True
        elif out_ext in ("png", "bmp", "jpg", "jpeg", "tga", "tiff"):
            is_audio = False

    target_fmt = fmt or (out_ext if out_ext else ("wav" if is_audio else "png"))

    if is_audio:
        print(f"Converting audio '{src.name}' -> '{dest}' (format={target_fmt.upper()})...")
        converted = garex.convert_audio(src, dest, format=target_fmt, backend=backend)  # type: ignore[arg-type]
    else:
        print(f"Converting image '{src.name}' -> '{dest}' (format={target_fmt.upper()})...")
        converted = garex.convert_image(src, dest, format=target_fmt, backend=backend)  # type: ignore[arg-type]

    print(f"Converted: {converted}")
    return 0


def cmd_list(archive_path: str, backend: str = "auto", as_json: bool = False) -> int:
    path = Path(archive_path)
    with garex.open_archive(path, backend=backend) as arc:  # type: ignore[arg-type]
        if as_json:
            payload = {
                "path": str(arc.path),
                "format": arc.format,
                "description": arc.description,
                "backend": arc.info.backend,
                "count": len(arc),
                "entries": [
                    {
                        "name": e.name,
                        "size": e.size,
                        "packed_size": e.packed_size,
                        "offset": e.offset,
                        "type": e.type,
                    }
                    for e in arc.entries()
                ],
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        print(f"Archive: {arc.path.name}")
        print(f"Format:  {arc.format} ({arc.description})")
        print(f"Entries: {len(arc)}\n")
        print(f"{'Size (bytes)':>12}  {'Packed':>10}  {'Offset':>10}  Name")
        print("-" * 65)

        for entry in arc.entries():
            packed_str = f"{entry.packed_size}" if entry.packed_size is not None else "-"
            offset_str = f"0x{entry.offset:08X}" if entry.offset >= 0 else "-"
            print(f"{entry.size:>12}  {packed_str:>10}  {offset_str:>10}  {entry.name}")

    return 0


def cmd_formats(kind: str = "all", backend: str = "auto", as_json: bool = False) -> int:
    formats = garex.supported_formats(backend=backend)  # type: ignore[arg-type]
    if kind != "all":
        formats = [f for f in formats if f.kind == kind]

    if as_json:
        payload = [
            {
                "tag": f.tag,
                "kind": f.kind,
                "status": f.status,
                "extensions": list(f.extensions),
                "can_create": f.can_create,
                "description": f.description,
            }
            for f in formats
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"{'Tag':<12} {'Kind':<8} {'Status':<8} {'Exts':<18} Description")
    print("-" * 75)
    for f in formats:
        exts = ", ".join(f.extensions[:3]) if f.extensions else "-"
        print(f"{f.tag:<12} {f.kind:<8} {f.status:<8} {exts:<18} {f.description}")

    print(f"\nTotal: {len(formats)} formats")
    return 0


def cmd_create(
    archive_path: str,
    inputs: list[str],
    fmt: str = "auto",
    base_dir: str | None = None,
    backend: str = "auto",
) -> int:
    dest = Path(archive_path)
    if len(inputs) == 1 and Path(inputs[0]).is_dir():
        target_inputs: str | Path | list[str | Path] = Path(inputs[0])
    else:
        target_inputs = [Path(p) for p in inputs]

    print(f"Creating archive at '{dest}' (format={fmt.upper()})...")
    with garex.create_archive(
        dest,
        target_inputs,
        format=fmt,
        base_dir=Path(base_dir) if base_dir else None,
        backend=backend,  # type: ignore[arg-type]
    ) as arc:
        print(f"Created {arc.format} archive at '{arc.path}' with {len(arc)} entries.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
