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



import ctypes
from collections import deque
from typing import Any, Callable, Optional
from unicorn import (
    Uc,
    UC_ARCH_M68K, 
    UC_MODE_BIG_ENDIAN,
    UC_HOOK_INTR,
    UC_HOOK_MEM_FETCH_UNMAPPED,
    UC_HOOK_MEM_READ_UNMAPPED,
    UC_HOOK_MEM_WRITE_UNMAPPED,
    UC_HOOK_BLOCK,

    )
from unicorn.unicorn import UcError
from unicorn.m68k_const import (UC_CPU_M68K_M68000,
    UC_M68K_REG_D0, UC_M68K_REG_D1, UC_M68K_REG_D2, UC_M68K_REG_D3,
    UC_M68K_REG_D4, UC_M68K_REG_D5, UC_M68K_REG_D6, UC_M68K_REG_D7,
    UC_M68K_REG_A0, UC_M68K_REG_A1, UC_M68K_REG_A2, UC_M68K_REG_A3,
    UC_M68K_REG_A4, UC_M68K_REG_A5, UC_M68K_REG_A6, UC_M68K_REG_A7,
    UC_M68K_REG_PC, UC_M68K_REG_SR,
)

D_REGS: tuple[int, ...] = (
    UC_M68K_REG_D0, UC_M68K_REG_D1, UC_M68K_REG_D2, UC_M68K_REG_D3,
    UC_M68K_REG_D4, UC_M68K_REG_D5, UC_M68K_REG_D6, UC_M68K_REG_D7,
)
A_REGS: tuple[int, ...] = (
    UC_M68K_REG_A0, UC_M68K_REG_A1, UC_M68K_REG_A2, UC_M68K_REG_A3,
    UC_M68K_REG_A4, UC_M68K_REG_A5, UC_M68K_REG_A6, UC_M68K_REG_A7,
)


class M68K:

    def __init__(self, bus: Any):
        self.bus: Any = bus
        # 8 Data Registers (D0-D7) & 8 Address Registers (A0-A7, A7 = SP)
        self.d: list[int] = [0] * 8
        self.a: list[int] = [0] * 8

        self.ssp: int = 0
        self.usp: int = 0

        self.pc: int = 0
        self.sr: int = 0x2700  # Supervisor mode, IRQ mask = 7
        self.cycles: int = 0

        # Neural Acceleration Profiler & Hook
        self.block_hits: dict[int, int] = {}
        self.neural_block_predictor: Optional[
            Callable[
                [list[int], list[int], int, int, Any],
                Optional[tuple[list[int], list[int], int, int, int]],
            ]
        ] = None
        self.hot_threshold: int = 50  # Offload block after 50 executions

        # Initialize Unicorn M68K fallback backend
        self.uc: Uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        self.uc.ctl_set_cpu_model(UC_CPU_M68K_M68000)
        self._map_memory_to_unicorn()

        self.uc.hook_add(
            UC_HOOK_MEM_READ_UNMAPPED
            | UC_HOOK_MEM_WRITE_UNMAPPED
            | UC_HOOK_MEM_FETCH_UNMAPPED,
            self._unmapped_mem_hook,
        )

        # Hook M68K CPU exceptions (TRAP, Line-A, Line-F) so Unicorn dispatches via vector table
        self._pending_exception: Optional[int] = None
        self.uc.hook_add(UC_HOOK_INTR, self._on_cpu_exception)

        self._recent_pcs: deque[int] = deque(maxlen=25)
        self.uc.hook_add(UC_HOOK_BLOCK, lambda uc, addr, sz, ud: self._recent_pcs.append(addr))

    def _unmapped_mem_hook(
        self, uc: Uc, access: int, address: int, size: int, value: int, user_data: Any
    ) -> bool:
        masked = address & 0xFFFFFF
        if (address >> 24) != 0:
            page_32 = address & ~0xFFF
            page_24 = masked & ~0xFFF
            if masked < 0x400000:
                uc.mem_map(page_32, 0x1000, 5)
                rom_slice = bytes(self.bus.rom[page_24 : page_24 + 0x1000])
                if len(rom_slice) < 0x1000:
                    rom_slice = rom_slice.ljust(0x1000, b"\x00")
                uc.mem_write(page_32, rom_slice)
                return True
            if masked >= 0xE00000:
                uc.mem_map_ptr(page_32, 0x1000, 3, self._ram_ptr + (page_24 & 0xFFFF))
                return True
        return False

        # Hook M68K CPU exceptions (TRAP, Line-A, Line-F) so Unicorn dispatches via vector table
        self._pending_exception: Optional[int] = None
        self.uc.hook_add(UC_HOOK_INTR, self._on_cpu_exception)

    def _on_cpu_exception(self, uc: Uc, intno: int, user_data: Any) -> None:
        """Captures M68K CPU exception vector number (TRAP, Line-A/F) when Unicorn halts."""
        self._pending_exception = intno
        uc.emu_stop()

    def _dispatch_m68k_exception(self, vector_num: int) -> None:
        # Push PC and SR onto Supervisor Stack (A7)
        self.a[7] = (self.a[7] - 4) & 0xFFFFFFFF
        self.bus.write32(self.a[7], self.pc)
        self.a[7] = (self.a[7] - 2) & 0xFFFFFFFF
        self.bus.write16(self.a[7], self.sr)

        self.sr |= 0x2000
        vector_addr = (vector_num & 0xFF) * 4
        self.pc = self.bus.read32(vector_addr)
        self.cycles += 34
        self._sync_to_unicorn(sync_sr=True)

    def _map_memory_to_unicorn(self) -> None:
        # 1. Map actual Cartridge ROM size (aligned to 64 KB, Read + Exec = 5)
        rom_mapped_size = min(0x400000, (len(self.bus.rom) + 0xFFFF) & ~0xFFFF)
        if rom_mapped_size > 0:
            self.uc.mem_map(0x000000, rom_mapped_size, 5)
            self.uc.mem_write(0x000000, bytes(self.bus.rom[:rom_mapped_size]))

        # 2. MMIO Bridge for Cartridge SRAM/Unused (rom_mapped_size - 0x9FFFFF) & Z80/IO/VDP (0xA00000 - 0xDFFFFF)
        self._sram_base = rom_mapped_size
        if self._sram_base < 0xA00000:
            self.uc.mmio_map(
                self._sram_base,
                0xA00000 - self._sram_base,
                self._sram_read_cb,
                None,
                self._sram_write_cb,
                None,
            )

        self.uc.mmio_map(
            0xA00000,
            0x400000,
            self._mmio_read_cb,
            None,
            self._mmio_write_cb,
            None,
        )

        # 3. Zero-copy map 64 KB Work RAM across 0xE00000 - 0xFFFFFF & 0xFFE00000 - 0xFFFFFFFF (RWX = 7)
        self._ram_ptr = self.bus.ram.ctypes.data_as(ctypes.c_void_p)
        for mirror_base in range(0xE00000, 0x1000000, 0x10000):
            self.uc.mem_map_ptr(mirror_base, 0x10000, 7, self._ram_ptr)
        for mirror_base in range(0xFFE00000, 0x100000000, 0x10000):
            self.uc.mem_map_ptr(mirror_base, 0x10000, 7, self._ram_ptr)

        
        # 24-bit bus wrap guard at 0x01000000 - 0x013FFFFF (ignores out-of-bounds post-increment writes)
        self.uc.mmio_map(
            0x01000000,
            0x400000,
            lambda uc, off, sz, ud: self.bus.read8(off) if sz == 1 else (self.bus.read16(off) if sz == 2 else self.bus.read32(off)),
            None,
            lambda uc, off, sz, val, ud: None,
            None,
        )

    def _sram_read_cb(self, uc: Uc, offset: int, size: int, user_data: Any) -> int:
        addr = self._sram_base + offset
        if size == 1:
            return self.bus.read8(addr)
        if size == 2:
            return self.bus.read16(addr)
        return self.bus.read32(addr)

    def _sram_write_cb(self, uc: Uc, offset: int, size: int, value: int, user_data: Any) -> None:
        addr = self._sram_base + offset
        if size == 1:
            self.bus.write8(addr, value)
        elif size == 2:
            self.bus.write16(addr, value)
        else:
            self.bus.write32(addr, value)

    def _mmio_read_cb(self, uc: Uc, offset: int, size: int, user_data: Any) -> int:
        addr = 0xA00000 + offset
        if size == 1:
            return self.bus.read8(addr)
        if size == 2:
            return self.bus.read16(addr)
        return self.bus.read32(addr)

    def _mmio_write_cb(self, uc: Uc, offset: int, size: int, value: int, user_data: Any) -> None:
        addr = 0xA00000 + offset
        if size == 1:
            self.bus.write8(addr, value)
        elif size == 2:
            self.bus.write16(addr, value)
        else:
            self.bus.write32(addr, value)

    def _sync_to_unicorn(self, sync_sr: bool = True) -> None:
        if sync_sr:
            self.uc.reg_write(UC_M68K_REG_SR, self.sr)
        for i in range(8):
            self.uc.reg_write(UC_M68K_REG_D0 + i, self.d[i])
            self.uc.reg_write(UC_M68K_REG_A0 + i, self.a[i])
        self.uc.reg_write(UC_M68K_REG_PC, self.pc)

    def _sync_from_unicorn(self) -> None:
        for i in range(8):
            self.d[i] = self.uc.reg_read(UC_M68K_REG_D0 + i) & 0xFFFFFFFF
            self.a[i] = self.uc.reg_read(UC_M68K_REG_A0 + i) & 0xFFFFFFFF
        if self.a[7] >= 0xFF000000:
            self.a[7] = 0x00FF0000 | (self.a[7] & 0xFFFF)
        self.pc = self.uc.reg_read(UC_M68K_REG_PC) & 0xFFFFFFFF
        self.sr = self.uc.reg_read(UC_M68K_REG_SR) & 0xFFFF
        if self.sr & 0x2000:
            self.ssp = self.a[7]
        else:
            self.usp = self.a[7]

    def reset(self) -> None:
        self.d = [0] * 8
        self.a = [0] * 8
        self.a[7] = self.bus.read32(0x000000)
        self.ssp = self.a[7]
        self.usp = 0
        self.pc = self.bus.read32(0x000004)
        self.sr = 0x2700
        self.cycles = 0
        self._sync_to_unicorn(sync_sr=True)

    def trigger_interrupt(self, level: int) -> None:
        """Triggers hardware IRQ (Level 4 = H-Blank, Level 6 = V-Blank)."""
        current_mask = (self.sr >> 8) & 0x07
        if level <= current_mask and level != 7:
            return

        # If currently in User Mode (S=0), save USP and switch A7 to SSP
        if (self.sr & 0x2000) == 0:
            self.usp = self.a[7]
            self.a[7] = self.ssp

        # Push PC and SR onto Supervisor Stack (A7)
        self.a[7] = (self.a[7] - 4) & 0xFFFFFFFF
        self.bus.write32(self.a[7], self.pc)
        self.a[7] = (self.a[7] - 2) & 0xFFFFFFFF
        self.bus.write16(self.a[7], self.sr)
        self.ssp = self.a[7]

        # Update SR interrupt mask and jump to Autovector (24 + level) * 4
        self.sr = (self.sr & 0xF8FF) | (level << 8) | 0x2000
        vector_addr = (24 + level) * 4
        self.pc = self.bus.read32(vector_addr)
        self.cycles += 44
        self._sync_to_unicorn(sync_sr=True)

    def step_block_or_instruction(self) -> int:
        """
        Executes a neural superblock if PC is a verified hot-spot;
        otherwise executes a single M68K instruction in Python (with Unicorn fallback).
        """
        entry_pc = self.pc
        hits = self.block_hits.get(entry_pc, 0) + 1
        self.block_hits[entry_pc] = hits

        # Neural M68K Superblock Offload Hook
        if self.neural_block_predictor is not None and hits >= self.hot_threshold:
            result = self.neural_block_predictor(self.d, self.a, self.sr, self.pc, self.bus)
            if result is not None:
                # Apply predicted register/PC/RAM state if confidence >= 99.99%
                self.d, self.a, self.sr, self.pc, consumed_cycles = result
                self.cycles += consumed_cycles
                self._sync_to_unicorn(sync_sr=True)
                return consumed_cycles

        # Fallback: Pure-Python Instruction Decode & Execute
        opcode = self.bus.read16(self.pc)
        self.pc = (self.pc + 2) & 0xFFFFFFFF
        return self._execute_opcode(opcode)

    def step_slice(self, target_cycles: int) -> None:
        """Executes M68K instructions/blocks until self.cycles reaches target_cycles."""
        while self.cycles < target_cycles:
            entry_pc = self.pc
            hits = self.block_hits.get(entry_pc, 0) + 1
            self.block_hits[entry_pc] = hits

            # 1. Neural M68K Superblock Offload Hook
            if self.neural_block_predictor is not None and hits >= self.hot_threshold:
                result = self.neural_block_predictor(self.d, self.a, self.sr, self.pc, self.bus)
                if result is not None:
                    self.d, self.a, self.sr, self.pc, consumed_cycles = result
                    self.cycles += consumed_cycles
                    self._sync_to_unicorn(sync_sr=True)
                    continue

            # 2. Batch-execute remaining scanline cycles in Unicorn C-engine
            # Handle privileged RTE (0x4E73) and STOP (0x4E72) cleanly before entering Unicorn
            # 2. Handle M68K Supervisor RTE (0x4E73) and STOP (0x4E72) cleanly in Python
            op = self.bus.read16(self.pc)
            if op == 0x4E73:  # RTE: pop SR and PC from Supervisor Stack (SSP)
                new_sr = self.bus.read16(self.a[7])
                self.pc = self.bus.read32(self.a[7] + 2) & 0xFFFFFF
                self.a[7] = (self.a[7] + 6) & 0xFFFFFFFF
                self.ssp = self.a[7]
                self.sr = new_sr
                if (self.sr & 0x2000) == 0:
                    self.a[7] = self.usp
                self.cycles += 20
                self._sync_to_unicorn(sync_sr=True)
                continue
            if op == 0x4E72:  # STOP #<imm>: load SR and halt until next IRQ
                self.sr = self.bus.read16((self.pc + 2) & 0xFFFFFFFF)
                self.pc = (self.pc + 4) & 0xFFFFFFFF
                self.cycles = target_cycles
                self._sync_to_unicorn(sync_sr=True)
                break
            # 3. Batch-execute remaining scanline cycles in Unicorn C-engine
            self._pending_exception = None
            self._sync_to_unicorn(sync_sr=True)
            try:
                self.uc.emu_start(self.pc, 0xFFFFFFFF, timeout=0, count=48)
                self._sync_from_unicorn()
                self.cycles = target_cycles
            except UcError as e:
                self._sync_from_unicorn()
                halted_op = self.bus.read16(self.pc)
                if halted_op == 0x4E73:  # RTE (Return from Exception)
                    new_sr = self.bus.read16(self.a[7])
                    self.pc = self.bus.read32(self.a[7] + 2) & 0xFFFFFF
                    self.a[7] = (self.a[7] + 6) & 0xFFFFFFFF
                    self.ssp = self.a[7]
                    self.sr = new_sr
                    if (self.sr & 0x2000) == 0:
                        self.a[7] = self.usp
                    self._sync_to_unicorn(sync_sr=True)
                    self.cycles = target_cycles
                    return
                if halted_op == 0x4E72:  # STOP #imm
                    self.sr = self.bus.read16(self.pc + 2)
                    self.pc = (self.pc + 4) & 0xFFFFFF
                    if (self.sr & 0x2000) == 0:
                        self.ssp = self.a[7]
                        self.a[7] = self.usp
                    self._sync_to_unicorn(sync_sr=True)
                    self.cycles = target_cycles
                    return
                if self._pending_exception is not None:
                    self._dispatch_m68k_exception(self._pending_exception)
                else:
                    a_regs = " ".join(f"A{i}=0x{self.a[i]:08X}" for i in range(8))
                    stack_words = " ".join(f"{self.bus.read16(self.a[7] + i * 2):04X}" for i in range(12))
                    uniq_pcs = list(dict.fromkeys(self._recent_pcs))[-4:]
                    code_dump = " | ".join(
                        f"0x{p:06X}: [{' '.join(f'{self.bus.read16(p - 4 + i * 2):04X}' for i in range(8))}]"
                        for p in uniq_pcs
                    )
                    raise RuntimeError(
                        f"Unicorn halted at PC=0x{self.pc:06X} (Opcode=0x{halted_op:04X}) [{a_regs}] SP_dump=[{stack_words}] code=[{code_dump}]: {e}"
                    ) from e

    def _execute_opcode(self, op: int) -> int:
        # Sample core instructions needed for Genesis boot sequences:

        # 0x4E71: NOP
        if op == 0x4E71:
            self.cycles += 4
            return 4

        # 0x4E75: RTS (Return from Subroutine)
        if op == 0x4E75:
            self.pc = self.bus.read32(self.a[7])
            self.a[7] = (self.a[7] + 4) & 0xFFFFFFFF
            self.cycles += 16
            return 16

        # 0x4E73: RTE (Return from Exception / Interrupt)
        if op == 0x4E73:
            self.sr = self.bus.read16(self.a[7])
            self.a[7] = (self.a[7] + 2) & 0xFFFFFFFF
            self.pc = self.bus.read32(self.a[7])
            self.a[7] = (self.a[7] + 4) & 0xFFFFFFFF
            self.cycles += 20
            return 20

        # 0x7000 - 0x7E00: MOVEQ #<data>, Dn
        if (op & 0xF100) == 0x7000:
            reg = (op >> 9) & 0x07
            imm = op & 0xFF
            # Sign-extend 8-bit immediate to 32-bit
            if imm & 0x80:
                imm |= 0xFFFFFF00
            self.d[reg] = imm & 0xFFFFFFFF
            self._set_nz_flags(self.d[reg], 32)
            self.cycles += 4
            return 4

        # 0x6000 - 0x60FF: BRA (Branch Always)
        if (op & 0xFF00) == 0x6000:
            disp = op & 0xFF
            if disp == 0x00:
                disp = self._sign_extend16(self.bus.read16(self.pc))
                self.pc = (self.pc + disp) & 0xFFFFFFFF
            else:
                disp = self._sign_extend8(disp)
                self.pc = (self.pc + disp) & 0xFFFFFFFF
            self.cycles += 10
            return 10

        # 0x46FC: MOVE #<imm>, SR (Used by Genesis games to enable V-Blank IRQs)
        if op == 0x46FC:
            self.sr = self.bus.read16(self.pc)
            self.pc = (self.pc + 2) & 0xFFFFFFFF
            self.cycles += 12
            return 12

        # Unimplemented opcode fallback: rewind PC by 2 bytes and execute 1 instruction in Unicorn
        instr_pc = (self.pc - 2) & 0xFFFFFFFF
        self.pc = instr_pc
        self._sync_to_unicorn(sync_sr=False)
        self.uc.emu_start(instr_pc, 0xFFFFFFFF, timeout=200)
        self._sync_from_unicorn()

        self.cycles += 8
        return 8

    def _set_nz_flags(self, val: int, bits: int) -> None:
        msb = 1 << (bits - 1)
        mask = (1 << bits) - 1
        val &= mask
        self.sr &= ~0x000F  # Clear N, Z, V, C
        if val == 0:
            self.sr |= 0x0004  # Z flag
        if val & msb:
            self.sr |= 0x0008  # N flag

    @staticmethod
    def _sign_extend8(v: int) -> int:
        return v - 0x100 if (v & 0x80) else v

    @staticmethod
    def _sign_extend16(v: int) -> int:
        return v - 0x10000 if (v & 0x8000) else v
