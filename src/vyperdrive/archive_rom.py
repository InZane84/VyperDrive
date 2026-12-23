# SPDX-License-Identifier: MIT
"""Bounded, disposable ZIP loader for single-file cartridge ROMs.

Never extracts an archive by its member paths. Original files and save
identities remain owned by the frontend; this module supplies only a load path.
"""
from __future__ import annotations

import atexit
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import tempfile
import uuid
import zipfile
import zlib

MAX_ROM_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_DIRECTORY_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 1024
MAX_RATIO = 1000
CHUNK = 1024 * 1024

# These cores accept standalone cartridge images. Disc, arcade, DOS and Xbox
# archive sets have different semantics and must not be flattened this way.
CARTRIDGE_EXTENSIONS = {
    "fceumm": "nes fds unf unif",
    "nestopia": "nes fds unf unif",
    "quicknes": "nes",
    "snes9x": "sfc smc fig bs",
    "snes9x2002": "sfc smc fig bs",
    "snes9x2005": "sfc smc fig bs",
    "snes9x2010": "sfc smc fig bs",
    "bsnes": "sfc smc",
    "gambatte": "gb gbc dmg",
    "tgbdual": "gb gbc",
    "sameboy": "gb gbc",
    "mgba": "gba gb gbc",
    "vba_next": "gba",
    "mupen64plus_next": "n64 z64 v64",
    "parallel_n64": "n64 z64 v64",
    "genesis_plus_gx": "md gen smd bin sms gg sg",
    "picodrive": "md gen smd bin sms 32x",
    "stella": "a26 bin",
    "stella2014": "a26 bin",
    "prosystem": "a78 bin",
    "a5200": "a52 bin rom",
    "handy": "lnx lyx",
    "mednafen_pce_fast": "pce sgx",
    "mednafen_pce": "pce sgx",
    "mednafen_supergrafx": "pce sgx",
    "mednafen_ngp": "ngp ngc",
    "mednafen_vb": "vb vboy",
    "mednafen_wswan": "ws wsc",
}
_BAD_SUFFIXES = {
    ".zip", ".7z", ".rar", ".gz", ".bz2", ".xz", ".tar", ".tgz",
    ".cue", ".ccd", ".gdi", ".m3u", ".iso", ".chd", ".cso", ".pbp",
    ".exe", ".dll", ".com", ".bat", ".cmd", ".ps1", ".lnk",
}


class ArchiveError(ValueError):
    pass


def archive_extensions(core_path, valid_extensions, *, block_extract=False) -> set[str]:
    if not core_path or block_extract:
        return set()
    core = Path(core_path).stem.lower().removesuffix("_libretro")
    allowed = CARTRIDGE_EXTENSIONS.get(core, "").split()
    advertised = {str(ext).lower().lstrip(".") for ext in valid_extensions}
    return {"." + ext for ext in allowed if ext in advertised}


def _preflight(file_obj) -> None:
    """Bound central-directory parsing before zipfile allocates entry objects."""
    size = os.fstat(file_obj.fileno()).st_size
    if size > MAX_ARCHIVE_BYTES:
        raise ArchiveError("ZIP is too large for cartridge extraction (128 MiB limit).")
    file_obj.seek(max(0, size - 65557))
    tail = file_obj.read()
    # Find EOCD with a comment length exactly matching remaining bytes.
    end = len(tail)
    while True:
        pos = tail.rfind(b"PK\x05\x06", 0, end)
        if pos < 0:
            raise ArchiveError("Invalid or truncated ZIP archive.")
        if len(tail) - pos >= 22:
            _, disk, directory_disk, disk_count, count, cd_size, cd_offset, comment = (
                struct.unpack_from("<4s4H2LH", tail, pos)
            )
            if pos + 22 + comment == len(tail):
                break
        end = pos
    if disk or directory_disk or disk_count != count:
        raise ArchiveError("Split ZIP archives are not supported.")
    if count > MAX_ENTRIES or cd_size > MAX_DIRECTORY_BYTES or cd_offset == 0xFFFFFFFF:
        raise ArchiveError("ZIP directory exceeds safe cartridge limits.")
    if cd_offset + cd_size > size - (len(tail) - pos):
        raise ArchiveError("Invalid ZIP directory bounds.")
    file_obj.seek(0)


def _member_name(info: zipfile.ZipInfo) -> str:
    name = info.orig_filename
    # Validate even unselected members; ZIPs are never expanded as a tree.
    if not name or "\0" in name or "\\" in name or name.startswith("/") or ":" in name:
        raise ArchiveError("Unsafe path inside ZIP archive.")
    pieces = name.rstrip("/").split("/")
    if any(not p or p in (".", "..") or p.endswith((" ", ".")) for p in pieces):
        raise ArchiveError("Unsafe path inside ZIP archive.")
    if any(any(ord(c) < 32 for c in p) for p in pieces):
        raise ArchiveError("Unsafe name inside ZIP archive.")
    mode = stat.S_IFMT(info.external_attr >> 16)
    if mode not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise ArchiveError("ZIP contains a link or special file.")
    if info.flag_bits & 1:
        raise ArchiveError("Encrypted ZIP entries are not supported.")
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ArchiveError("Unsupported ZIP compression method.")
    if info.is_dir():
        if info.file_size or mode == stat.S_IFREG:
            raise ArchiveError("Invalid ZIP directory entry.")
    elif mode == stat.S_IFDIR:
        raise ArchiveError("Invalid ZIP file entry.")
    return name.rstrip("/").casefold()


def _candidate(zf: zipfile.ZipFile, extensions: set[str]) -> zipfile.ZipInfo:
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise ArchiveError("ZIP contains too many entries.")
    total = 0
    seen = set()
    choices = []
    for info in infos:
        normalized = _member_name(info)
        if normalized in seen:
            raise ArchiveError("ZIP contains duplicate member names.")
        seen.add(normalized)
        if info.is_dir():
            continue
        total += info.file_size
        if total > MAX_ROM_BYTES:
            raise ArchiveError("ZIP expanded data exceeds 128 MiB.")
        if info.file_size > CHUNK and info.file_size > max(1, info.compress_size) * MAX_RATIO:
            raise ArchiveError("ZIP compression ratio exceeds safe bounds.")
        suffix = PurePosixPath(info.filename).suffix.lower()
        if suffix in _BAD_SUFFIXES:
            raise ArchiveError("Nested, executable or disc-set entries are unsupported.")
        if suffix in extensions:
            choices.append(info)
    if len(choices) != 1:
        raise ArchiveError(f"ZIP must contain exactly one compatible cartridge ROM; found {len(choices)}.")
    if not choices[0].file_size:
        raise ArchiveError("ZIP cartridge ROM is empty.")
    return choices[0]


def extract_zip(source: Path, target_dir: Path, extensions: set[str]) -> Path:
    """Extract one member to an empty, private directory; preserve archive."""
    if not extensions:
        raise ArchiveError("This core does not support single-file ZIP extraction.")
    try:
        with Path(source).open("rb") as archive:
            _preflight(archive)
            with zipfile.ZipFile(archive) as zf:
                entry = _candidate(zf, extensions)
                member = PurePosixPath(entry.filename)
                safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", member.stem).strip("_")[:80] or "game"
                target = target_dir / ("rom-" + safe_stem + member.suffix.lower())
                written = 0
                created = False
                try:
                    with zf.open(entry) as src, target.open("xb") as dst:
                        created = True
                        while part := src.read(CHUNK):
                            written += len(part)
                            if written > MAX_ROM_BYTES or written > entry.file_size:
                                raise ArchiveError("ZIP expanded data exceeds declared limits.")
                            dst.write(part)
                    if written != entry.file_size:
                        raise ArchiveError("ZIP member size mismatch.")
                except BaseException:
                    if created:
                        target.unlink(missing_ok=True)
                    raise
                return target
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OverflowError) as exc:
        raise ArchiveError(f"Cannot read ZIP cartridge: {exc}") from exc


def _lock(file_obj) -> None:
    file_obj.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(file_obj.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file_obj.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(file_obj) -> None:
    file_obj.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(file_obj.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)


class ArchiveCache:
    """At most one active ROM and one replacement staged per frontend process.

    Session directories use an OS lock so a later process can remove abandoned
    cache directories without removing live ROMs. No persistence is needed.
    """
    def __init__(self, root: Path):
        self.root = Path(root)
        self.session = None
        self.lock_file = None
        self.active = None
        self.pending = None
        self.active_payload = None
        self.pending_payload = None
        self._registered = False

    def _start(self):
        if self.session is not None:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        # Remove only recognizable, unlocked temporary sessions from this
        # dedicated profile cache. Do not touch arbitrary files.
        for stale in self.root.glob("session-*"):
            try:
                if (not stale.is_dir() or stale.is_symlink()
                        or getattr(os.path, "isjunction", lambda _: False)(stale)):
                    continue
                with (stale / ".lock").open("r+b") as mark:
                    _lock(mark)
                    _unlock(mark)
                shutil.rmtree(stale)
            except OSError:
                pass
        session = Path(tempfile.mkdtemp(dir=self.root, prefix="session-"))
        mark = None
        try:
            mark = (session / ".lock").open("w+b")
            mark.write(b"\0")
            mark.flush()
            _lock(mark)
        except BaseException:
            if mark is not None:
                mark.close()
            shutil.rmtree(session, ignore_errors=True)
            raise
        self.session, self.lock_file = session, mark
        if not self._registered:
            atexit.register(self.close)
            self._registered = True

    def _clean_unused(self, keep):
        if self.session is None:
            return
        for slot in self.session.glob("rom-*"):
            if slot != keep:
                shutil.rmtree(slot)
        # If deletion failed, the exception prevents allocation of more cache.

    def prepare(self, rom, core_path, valid_extensions, *, block_extract=False):
        self.discard()
        if rom is None:
            return None
        rom = Path(rom)
        suffix = rom.suffix.lower()
        if suffix == ".7z":
            raise ArchiveError("7z extraction is not supported yet; use a standalone ROM or ZIP.")
        if suffix != ".zip":
            return rom

        extensions = archive_extensions(core_path, valid_extensions, block_extract=block_extract)
        if not extensions:
            raise ArchiveError("ZIP extraction is supported only for compatible single-file cartridge cores.")
        self._start()
        self._clean_unused(self.active)
        slot = self.session / ("rom-" + uuid.uuid4().hex)
        slot.mkdir()
        self.pending = slot
        try:
            self.pending_payload = extract_zip(rom, slot, extensions)
            return self.pending_payload
        except BaseException:
            self.discard()
            raise

    def _release(self, slot):
        if slot is not None:
            try:
                shutil.rmtree(slot)
            except OSError as exc:
                print(f"[ARCHIVE] Temporary cache cleanup deferred: {exc}", flush=True)

    def commit(self):
        previous = self.active
        self.active, self.pending = self.pending, None
        self.active_payload, self.pending_payload = self.pending_payload, None
        self._release(previous)

    def discard(self):
        candidate, self.pending = self.pending, None
        self.pending_payload = None
        self._release(candidate)

    def release_active(self):
        old, self.active = self.active, None
        self.active_payload = None
        self._release(old)

    def close(self):
        self.discard()
        self.release_active()
        if self.lock_file is not None:
            try:
                _unlock(self.lock_file)
            except OSError:
                pass
            self.lock_file.close()
        self.lock_file = None
        if self.session is not None:
            self._release(self.session)
        self.session = None
