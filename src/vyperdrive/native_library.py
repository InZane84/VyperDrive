# SPDX-License-Identifier: MIT
"""Release one explicitly acquired ctypes library reference."""

import _ctypes
import ctypes
import logging
import os

logger = logging.getLogger(__name__)


def release_library_reference(library: ctypes.CDLL) -> None:
    # CDLL objects do not release their dlopen reference on deletion.
    # Release exactly our reference, never drain somebody else's references.
    try:
        if os.name == "nt":
            _ctypes.FreeLibrary(library._handle)
        else:
            _ctypes.dlclose(library._handle)
    except (AttributeError, OSError):
        logger.warning("Could not release native library reference: %s",
                       library._name, exc_info=True)
