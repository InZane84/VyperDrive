# SPDX-License-Identifier: MIT
"""Stable, path-based names for frontend-managed SRAM and save states.

Legacy stem-only files cannot identify which ROM produced them. Never
silently claim those files for a particular ROM.
"""

import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

_NAMESPACE = "by-path-v1"
_SAVE_SUFFIX = re.compile(r"\.(?:srm|ss[0-9]+)\Z")


def _canonical_path(path: str | Path) -> str:
    return os.path.normcase(os.fspath(Path(path).expanduser().resolve()))


def _readable(value: str, limit: int, fallback: str) -> str:
    # The digest carries identity; these short ASCII labels are cosmetic.
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")[:limit] or fallback


def _check_suffix(suffix: str) -> None:
    if not _SAVE_SUFFIX.fullmatch(suffix):
        raise ValueError(f"Unsupported save suffix: {suffix!r}")


def save_path_for(
    base_dir: Path,
    rom: Path,
    *,
    core_path: str | Path | None,
    core_name: str,
    suffix: str,
) -> Path:
    """Return the new path and create its parent directory.

    Canonical path identity deliberately distinguishes separate content paths,
    even if names and bytes match. It follows symlink aliases. Moving/replacing
    files is not content-addressed; a replacement at the same path inherits
    the old identity and a move to another path gets a different identity.
    """
    _check_suffix(suffix)
    rom_id = _canonical_path(rom)
    if core_path:
        core_id = _canonical_path(core_path)
        core_label = Path(core_id).stem
        core_kind = b"path"
    else:
        # Only for callers with no library path. Preserve full name in identity.
        core_id = core_name
        core_label = core_name
        core_kind = b"name"

    # OS path/name strings cannot contain NUL in a real path. Separate fields
    # explicitly so different component boundaries also get different hashes.
    identity = b"vyperdrive-save-path-v1\0" + b"\0".join(
        [core_kind, os.fsencode(core_id), os.fsencode(rom_id)]
    )
    digest = hashlib.sha256(identity).hexdigest()
    core_slug = _readable(core_label, 16, "core")
    rom_slug = _readable(Path(rom_id).stem, 24, "game")
    save_root = Path(base_dir) / _NAMESPACE
    save_root.mkdir(parents=True, exist_ok=True)
    return save_root / f"{core_slug}-{rom_slug}--{digest}{suffix}"


def legacy_save_path_for(
    base_dir: Path, rom: Path, *, core_name: str, suffix: str
) -> Path:
    """Return the old name verbatim (without creating or modifying files)."""
    _check_suffix(suffix)
    old_slug = (
        "".join(c.lower() if c.isalnum() else "_" for c in core_name)
        .strip("_") or "default"
    )
    return Path(base_dir) / old_slug / f"{rom.stem}{suffix}"


def legacy_migration_notice(legacy: Path, target: Path) -> str | None:
    """Explain manual import only if a legacy file exists and no new file does.

    Call on explicit boot/load, not every render frame. Do not use the legacy
    file as an automatic fallback; a same-stem game could own it instead.
    """
    if legacy.is_file() and not target.exists() and not target.is_symlink():
        return (
            "[SAVE] Legacy save found. Its ROM identity is ambiguous; "
            "it has been kept unchanged. With VyperDrive closed, use the "
            "save_identity import-legacy command with the exact paths below "
            "ONLY if you know this save belongs to this exact game/core. "
            "Import will refuse to overwrite a new save.\n"
            f"Legacy: {legacy}\nNew: {target}"
        )
    return None


def import_legacy_save(source: Path, target: Path, *, confirmed: bool = False) -> None:
    """Copy an explicitly identified legacy save, committing without overwrite.

    Use a same-directory temporary file and an atomic hard-link publication.
    A filesystem without hard-link support fails safely rather than risking a
    partial or overwritten save. The original is never moved or deleted.
    """
    if not confirmed:
        raise ValueError("Explicit confirmation of legacy save ownership is required")
    source = Path(source).expanduser()
    target = Path(target).expanduser()
    _check_suffix(source.suffix)
    if source.suffix != target.suffix:
        raise ValueError("Legacy source and new target must have the same save suffix")
    # Require the exact versioned identity filename shown by the frontend.
    if target.parent.name != _NAMESPACE or not re.fullmatch(
        r"[a-z0-9_]{1,16}-[a-z0-9_]{1,24}--[a-f0-9]{64}\.(?:srm|ss[0-9]+)",
        target.name,
    ):
        raise ValueError("Select the exact new save path shown by VyperDrive")
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.resolve() == target.resolve():
        raise ValueError("Source and destination must be different")
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"New save already exists; not overwritten: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with source.open("rb") as src, tempfile.NamedTemporaryFile(
            mode="wb", prefix=".legacy-import-", suffix=".tmp",
            dir=target.parent, delete=False,
        ) as tmp:
            temp_path = Path(tmp.name)
            shutil.copyfileobj(src, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        # Atomic no-overwrite: unlike replace(), link() fails if any other
        # writer created the target between the precheck and publication.
        os.link(temp_path, target)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    # Best-effort directory synchronization, where supported.
    if os.name == "posix":
        try:
            fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Import a manually identified VyperDrive legacy save")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import-legacy", help="copy a legacy save; never overwrite existing progress")
    imp.add_argument("source", type=Path, help="exact legacy path reported by VyperDrive")
    imp.add_argument("target", type=Path, help="exact new path reported by VyperDrive")
    imp.add_argument(
        "--confirm-ownership", required=True, action="store_true",
        help="confirm the chosen legacy file belongs to this game/core and VyperDrive is closed",
    )
    args = parser.parse_args()
    try:
        import_legacy_save(args.source, args.target, confirmed=args.confirm_ownership)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Legacy import refused: {exc}\n")
    print(f"Imported to {args.target}. Original legacy file retained.")


if __name__ == "__main__":
    main()
