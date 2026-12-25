# SPDX-License-Identifier: MIT


"""VyperDrive - A libretro frontend."""

from importlib.metadata import PackageNotFoundError, version as _pkg_version

try:
    __version__ = _pkg_version("vyperdrive")
except PackageNotFoundError:
    __version__ = "0.6.0"
