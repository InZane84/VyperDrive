# SPDX-FileCopyrightText: 2026 <InZane>
# SPDX-License-Identifier: GPL-2.0-only
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; version 2 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.



import numpy as np

from typing import Any, Protocol, Self, overload

class BitField:
    """Declarative bitfield descriptor that works on both scalars and NumPy arrays."""
    def __init__(self, lsb: int, width: int) -> None:
        self.lsb = lsb
        self.mask = (1 << width) - 1

    @overload
    def __get__(self, obj: None, objtype: Any = None) -> Self: ...

    @overload
    def __get__[T: (int, np.ndarray)](self, obj: "BitStruct[T]", objtype: Any = None) -> T: ...

    def __get__(self, obj: "BitStruct[Any] | None", objtype: Any = None) -> Any:
        if obj is None:
            return self
        return (obj._raw >> self.lsb) & self.mask

    def __set__(self, obj: "BitStruct[Any]", value: Any) -> None:
        shifted_mask = self.mask << self.lsb
        new_bits = (value & self.mask) << self.lsb

        if isinstance(obj._raw, np.ndarray):
            clear_mask = np.invert(np.array(shifted_mask, dtype=obj._raw.dtype))
            obj._raw = (obj._raw & clear_mask) | new_bits
        else:
            obj._raw = (obj._raw & ~shifted_mask) | new_bits


class BitStruct[T: (int, np.ndarray)]:
    """Base class for single hardware words (BitStruct[int]) or tables (BitStruct[np.ndarray])."""
    _raw: T

    def __init__(self, raw: T) -> None:
        self._raw = raw

    def __getitem__(self, idx: Any) -> Self:
        if isinstance(self._raw, np.ndarray):
            return self.__class__(self._raw[idx])  # type: ignore[arg-type]
        raise TypeError(f"{self.__class__.__name__} wraps a scalar int and cannot be sliced.")


class RegField2:
    """Declarative bitfield bound to a specific register inside a register bank."""
    def __init__(self, reg: int, lsb: int, width: int, shift_left: int = 0):
        self.reg = reg
        self.lsb = lsb
        self.mask = (1 << width) - 1
        self.shift_left = shift_left

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        val = (obj._regs[self.reg] >> self.lsb) & self.mask
        return val << self.shift_left

    def __set__(self, obj, value):
        raw_val = value >> self.shift_left
        cleared = obj._regs[self.reg] & ~(self.mask << self.lsb)
        obj._regs[self.reg] = cleared | ((raw_val & self.mask) << self.lsb)


class HasRegs(Protocol):
    """Structural protocol for any register bank exposing a mutable byte buffer `_regs`."""
    _regs: bytearray


class RegField:
    """Declarative bitfield bound to a specific register inside a register bank."""
    def __init__(self, reg: int, lsb: int, width: int, shift_left: int = 0) -> None:
        self.reg = reg
        self.lsb = lsb
        self.mask = (1 << width) - 1
        self.shift_left = shift_left

    @overload
    def __get__(self, obj: None, objtype: Any = None) -> Self: ...

    @overload
    def __get__(self, obj: HasRegs, objtype: Any = None) -> int: ...

    def __get__(self, obj: HasRegs | None, objtype: Any = None) -> Self | int:
        if obj is None:
            return self
        val = (obj._regs[self.reg] >> self.lsb) & self.mask
        return val << self.shift_left

    def __set__(self, obj: HasRegs, value: int) -> None:
        raw_val = value >> self.shift_left
        cleared = obj._regs[self.reg] & ~(self.mask << self.lsb)
        obj._regs[self.reg] = cleared | ((raw_val & self.mask) << self.lsb)