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
from typing import Any, Protocol
from .hw_types import BitField, BitStruct

class MegaDriveBus:

    def __init__(self, rom_bytes: bytes, vdp):

        self.cpu: Any = None

        self.vdp = vdp
        self.vdp.bus = self
        # Pad ROM to at least 4 MB for safe out-of-bounds reads
        rom_arr = np.frombuffer(rom_bytes, dtype=np.uint8)
        self.rom = np.zeros(max(0x400000, len(rom_arr)), dtype=np.uint8)
        self.rom[: len(rom_arr)] = rom_arr

        # 64 KB M68K Work RAM (0xFF0000 - 0xFFFFFF)
        self.ram = np.zeros(0x10000, dtype=np.uint8)

        self.sram = bytearray(0x10000)

        # 8 KB Z80 Sound RAM (0xA00000 - 0xA01FFF)
        self.z80_ram = np.zeros(0x2000, dtype=np.uint8)
        self.z80_bus_req = 0
        self.z80_reset = 0

        # Controller state (Active Low: 1 = unpressed, 0 = pressed)
        self.pad1_state = 0xFF
        self.pad1_th: int = 0x40

    def read8(self, addr: int) -> int:
        addr &= 0xFFFFFF  # 24-bit address bus

        # 0x200000 - 0x20FFFF: Battery-backed Cartridge SRAM (e.g., Phantasy Star II)
        if 0x200000 <= addr <= 0x20FFFF:
            return int(self.sram[addr & 0xFFFF])

        # 0x000000 - 0x3FFFFF: Cartridge ROM
        if addr < 0x400000:
            return int(self.rom[addr]) if addr < len(self.rom) else 0xFF

        # 0xA00000 - 0xA0FFFF: Z80 Address Space & YM2612 FM Synth
        if 0xA00000 <= addr <= 0xA0FFFF:
            if 0xA04000 <= addr <= 0xA04003:
                return 0x00  # YM2612 Status: Bit 7 = 0 (Not Busy)
            return int(self.z80_ram[addr & 0x1FFF])

        # 0xA10000 - 0xA1001F: System I/O & Joypads
        if 0xA10000 <= addr <= 0xA1001F:
            reg = addr & 0x1F
            if reg in (0x00, 0x01):
                return 0xA0  # Overseas (US/EU), NTSC, no expansion
            if reg in (0x02, 0x03):
                # Bit 0=Up, 1=Down, 2=Left, 3=Right, 4=B, 5=C, 6=A, 7=Start (active-low)
                s = self.pad1_state
                if self.pad1_th & 0x40:
                    # TH=1: 0 1 C B R L D U
                    return 0x40 | (s & 0x3F)
                else:
                    # TH=0: 0 0 Start A 0 0 D U
                    start_bit = (s >> 2) & 0x20  # bit 7 -> bit 5
                    a_bit = (s >> 2) & 0x10      # bit 6 -> bit 4
                    return start_bit | a_bit | (s & 0x03)

            return 0x00

        # 0xA11100 - 0xA11101: Z80 Bus Request Status
        if addr in (0xA11100, 0xA11101):
            if addr == 0xA11100:
                return 0x00 if self.z80_bus_req else 0x01
            return 0x00

        # 0xC00000 - 0xC0001F: VDP Status & HV Counter (8-bit reads)
        if 0xC00000 <= addr <= 0xC0001F:
            port = addr & 0x1F

            # VDP Data Port (8-bit reads)
            if port in (0x00, 0x01, 0x02, 0x03):
                data = self.vdp.read_data()

                # Even address returns MSB; odd address returns LSB.
                if (port & 1) == 0:
                    return (data >> 8) & 0xFF

                return data & 0xFF

            if port in (0x04, 0x06):
                return (self.vdp.read_control() >> 8) & 0xFF
            if port in (0x05, 0x07):
                return self.vdp.read_control() & 0xFF
            if 0x08 <= port <= 0x0F:
                hv = self.vdp.read_hv()
                return (hv >> 8) & 0xFF if (port & 1) == 0 else (hv & 0xFF)
            return 0x00

        # 0xE00000 - 0xFFFFFF: 68K Work RAM (mirrored every 64 KB)
        if addr >= 0xE00000:
            return int(self.ram[addr & 0xFFFF])

        return 0xFF

    def write8(self, addr: int, val: int):
        addr &= 0xFFFFFF
        val &= 0xFF

        if 0x200000 <= addr <= 0x20FFFF:
            self.sram[addr & 0xFFFF] = val
            return
        if 0xA00000 <= addr <= 0xA0FFFF:
            self.z80_ram[addr & 0x1FFF] = val
        elif 0xA10000 <= addr <= 0xA1001F:
            if (addr & 0x1F) in (0x02, 0x03):
                self.pad1_th = val & 0x40
        elif addr == 0xA11100:
            self.z80_bus_req = val & 0x01
        elif addr == 0xA11200:
            self.z80_reset = val & 0x01
        elif 0xC00000 <= addr <= 0xC0001F:
            # 8-bit VDP writes duplicate the byte across upper and lower halves
            self.write16(addr & ~1, (val << 8) | val)
        elif addr >= 0xE00000:
            self.ram[addr & 0xFFFF] = val


    # Big-Endian 16-bit and 32-bit bus helpers
    def read16(self, addr: int) -> int:
        addr &= 0xFFFFFF
        if 0xC00000 <= addr <= 0xC0001F:
            port = addr & 0x1E
            if port in (0x00, 0x02):
                return self.vdp.read_data()
            if port in (0x04, 0x06):
                return self.vdp.read_control()
            if 0x08 <= port <= 0x0E:
                return self.vdp.read_hv()
            return 0x0000
        return (self.read8(addr) << 8) | self.read8(addr + 1)


    def write16(self, addr: int, val: int):
        addr &= 0xFFFFFF
        val &= 0xFFFF
        if 0xC00000 <= addr <= 0xC0001F:
            port = addr & 0x1E
            if port in (0x00, 0x02):
                self.vdp.write_data(val)
            elif port in (0x04, 0x06):
                if (val & 0xC0FF) == 0x8093 and not getattr(self, "_logged_bus_93", False):
                    self._logged_bus_93 = True
                    from unicorn.m68k_const import UC_M68K_REG_PC, UC_M68K_REG_A0
                    live_pc = self.cpu.uc.reg_read(UC_M68K_REG_PC) if getattr(self, "cpu", None) else 0
                    a_dump = " ".join(
                        f"A{i}=0x{self.cpu.uc.reg_read(UC_M68K_REG_A0 + i):08X}" for i in range(8)
                    ) if getattr(self, "cpu", None) else ""
                    ops = " ".join(f"{self.read16(live_pc - 4 + i * 2):04X}" for i in range(8))
                    print(f"[BUS DEBUG] 0x{val:04X} @ PC=0x{live_pc:06X} [{a_dump}] ops=[{ops}]")
                self.vdp.write_control(val)
            return

        self.write8(addr, (val >> 8) & 0xFF)
        self.write8(addr + 1, val & 0xFF)

    def read32(self, addr: int) -> int:
        return (self.read16(addr) << 16) | self.read16(addr + 2)

    def write32(self, addr: int, val: int):
        self.write16(addr, (val >> 16) & 0xFFFF)
        self.write16(addr + 2, val & 0xFFFF)


class BusDevice(Protocol):
    """Structural interface satisfied by ROM, WorkRAM, VDP, I/O Ports, and Z80."""
    def read8(self, offset: int) -> int: ...
    def write8(self, offset: int, value: int) -> None: ...
    def read16(self, offset: int) -> int: ...
    def write16(self, offset: int, value: int) -> None: ...


class Address24(BitStruct[int]):
    """Cleanly decomposes any 32-bit M68K address into its 24-bit bus components."""
    bus_addr = BitField(lsb=0,  width=24)  # Masks off upper 8 bits automatically
    bank     = BitField(lsb=21, width=3)   # Top 3 bits (0=ROM, 4=Z80, 5=IO, 6=VDP, 7=RAM)
    vdp_port = BitField(lsb=0,  width=5)   # VDP port offset (0x00=Data, 0x04=Ctrl, 0x08=HV)


class MemoryRegion:
    def __init__(self, name: str, start: int, end: int, device: BusDevice, mask: int) -> None:
        self.name = name
        self.start = start
        self.end = end
        self.device = device
        self.mask = mask

    def contains(self, addr24: int) -> bool:
        return self.start <= addr24 <= self.end


class GenesisBus:
    def __init__(
        self,
        rom: BusDevice,
        work_ram: BusDevice,
        vdp: BusDevice,
        io_ports: BusDevice,
        z80: BusDevice,
    ) -> None:
        
        self.regions: list[MemoryRegion] = [
            # Cartridge ROM/SRAM ($000000 - $3FFFFF)
            MemoryRegion("ROM", 0x000000, 0x3FFFFF, rom, mask=0x3FFFFF),

            # Z80 Address Space ($A00000 - $A0FFFF, 64KB window)
            MemoryRegion("Z80_BUS", 0xA00000, 0xA0FFFF, z80, mask=0x00FFFF),

            # Joypad/Version/Serial I/O Ports ($A10000 - $A1001F, mirrored every 32 bytes)
            MemoryRegion("IO_PORTS", 0xA10000, 0xA1001F, io_ports, mask=0x00001F),

            # System Control:Memory Mode ($A11000), Z80 BusReq ($A11100), Z80 Reset ($A11200), TMSS ($A14000)
            MemoryRegion("SYS_CTRL", 0xA10020, 0xA1FFFF, z80, mask=0x00FFFF),

            # VDP & PSG Ports ($C00000 - $DFFFFF, mirrored every 32 bytes across $C0-$DF)
            MemoryRegion("VDP", 0xC00000, 0xDFFFFF, vdp, mask=0x00001F),
            
            # 68000 Work RAM ($E00000 - $FFFFFF, 64KB mirrored 32 times)
            MemoryRegion("WORK_RAM", 0xE00000, 0xFFFFFF, work_ram, mask=0x00FFFF),
        ]

    def _resolve(self, raw_addr: int) -> tuple[BusDevice, int]:
        addr = Address24(raw_addr).bus_addr
        for region in self.regions:
            if region.contains(addr):
                return region.device, addr & region.mask
        raise MemoryError(f"Unmapped 24-bit bus access: {hex(addr)}")

    def read8(self, raw_addr: int) -> int:
        device, local_offset = self._resolve(raw_addr)
        return device.read8(local_offset)

    def write8(self, raw_addr: int, value: int) -> None:
        device, local_offset = self._resolve(raw_addr)
        device.write8(local_offset, value & 0xFF)

    def read16(self, raw_addr: int) -> int:
        device, local_offset = self._resolve(raw_addr)
        return device.read16(local_offset)

    def write16(self, raw_addr: int, value: int) -> None:
        device, local_offset = self._resolve(raw_addr)
        device.write16(local_offset, value & 0xFFFF)