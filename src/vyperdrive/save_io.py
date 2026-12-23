# SPDX-License-Identifier: MIT
"""Replace a save only after its complete contents reach a temporary file."""

import logging
import os
import stat
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    # Follow a configured save symlink rather than replacing the link itself.
    target = path.resolve()
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=f".{target.name}.", suffix=".tmp",
            dir=target.parent, delete=False,
        ) as temp:
            tmp_path = Path(temp.name)
            # Keep permissions of existing saves; new saves are private.
            if target.exists():
                os.chmod(tmp_path, stat.S_IMODE(target.stat().st_mode))
            if temp.write(data) != len(data):
                raise OSError("Incomplete save write")
            temp.flush()
            os.fsync(temp.fileno())

        # The temporary file is on the same filesystem. A failed write or
        # failed replacement never truncates the previous save.
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)

    # On POSIX, persist the rename as well. Some filesystems don't implement
    # directory fsync; report that separately because the save is already
    # committed and must not be reported as an uncommitted write.
    if os.name == "posix":
        try:
            fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            logger.warning("Save written, but directory sync failed: %s",
                           target, exc_info=True)
