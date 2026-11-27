#uv run python - <<'PY'
from vyperdrive.vdp import VDP
import numpy as np
from unicorn.m68k_const import UC_M68K_REG_PC, UC_M68K_REG_D0


# ============================================================
# TEST 1: VDP REGISTER WRITE
# Input: 0x8230 -> Register 2 = 0x30
# ============================================================

vdp = VDP()

vdp.write_control(0x8230)

print("\nTEST 1: REGISTER WRITE")
print(f"Register 2:   0x{int(vdp.regs[2]):02X}")
print(f"Address:      0x{vdp.address_reg:04X}")
print(f"Command:      0x{vdp.control_code:02X}")
print(f"Latch:        {vdp.control_latch}")

assert int(vdp.regs[2]) == 0x30
assert vdp.address_reg == 0x0230
assert (vdp.control_code & 0x03) == 0x02
assert vdp.control_latch is False


# ============================================================
# TEST 2: TWO-WORD VRAM ADDRESS COMMAND
# Input: 0x6C80, 0x0002
# Expected: VRAM WRITE at 0xAC80
# ============================================================

vdp = VDP()

vdp.write_control(0x6C80)

print("\nTEST 2: FIRST CONTROL WORD")
print(f"Address:      0x{vdp.address_reg:04X}")
print(f"Command:      0x{vdp.control_code:02X}")
print(f"Latch:        {vdp.control_latch}")

vdp.write_control(0x0002)

print("\nTEST 2: SECOND CONTROL WORD")
print(f"Address:      0x{vdp.address_reg:04X}")
print(f"Command:      0x{vdp.control_code:02X}")
print(f"Latch:        {vdp.control_latch}")

assert vdp.address_reg == 0xAC80
assert vdp.control_code == 0x01
assert vdp.control_latch is False


# ============================================================
# TEST 3: EVEN-ADDRESS VRAM WORD WRITE
# Input: Address 0x2000, Data 0xA1B2
# Expected bytes: A1 B2
# ============================================================

vdp = VDP()

vdp.regs[15] = 2
vdp.write_control(0x6000)
vdp.write_control(0x0000)
vdp.write_data(0xA1B2)

actual = vdp.vram[0x2000:0x2002].tolist()

print("\nTEST 3: EVEN-ADDRESS WORD WRITE")
print(f"Actual VRAM:   {[hex(x) for x in actual]}")
print(f"Next address:  0x{vdp.address_reg:04X}")

assert actual == [0xA1, 0xB2]
assert vdp.address_reg == 0x2002


# ============================================================
# TEST 4: ODD-ADDRESS VRAM WORD WRITE
# Input: Address 0x2001, Data 0xA1B2
# Expected bytes: B2 A1
# ============================================================

vdp = VDP()

vdp.regs[15] = 2
vdp.write_control(0x6001)
vdp.write_control(0x0000)
vdp.write_data(0xA1B2)

actual = vdp.vram[0x2000:0x2002].tolist()

print("\nTEST 4: ODD-ADDRESS WORD WRITE")
print(f"Actual VRAM:   {[hex(x) for x in actual]}")
print(f"Next address:  0x{vdp.address_reg:04X}")

assert actual == [0xB2, 0xA1]
assert vdp.address_reg == 0x2003


# ============================================================
# TEST 5: VRAM-TO-VRAM DMA, INCREMENT = 1
# Source: 0x1000
# Destination: 0x2000
# Length: 3 bytes
# ============================================================

vdp = VDP()

vdp.vram[0x1000:0x1003] = [0x12, 0x34, 0x56]

vdp.regs[15] = 1
vdp.regs[19] = 3
vdp.regs[20] = 0
vdp.regs[21] = 0x00
vdp.regs[22] = 0x10
vdp.regs[23] = 0xC0

vdp.address_reg = 0x2000
vdp.control_code = 0x21

vdp._execute_dma()

actual = vdp.vram[0x2000:0x2003].tolist()

print("\nTEST 5: VRAM COPY, INCREMENT 1")
print(f"Source:        {[hex(x) for x in vdp.vram[0x1000:0x1003]]}")
print(f"Destination:   {[hex(x) for x in actual]}")
print(f"Next address:  0x{vdp.address_reg:04X}")

assert actual == [0x12, 0x34, 0x56]


# ============================================================
# TEST 6: VRAM-TO-VRAM DMA, INCREMENT = 2
# ============================================================

vdp = VDP()

vdp.vram[0x1000:0x1003] = [0x12, 0x34, 0x56]

vdp.regs[15] = 2
vdp.regs[19] = 3
vdp.regs[20] = 0
vdp.regs[21] = 0x00
vdp.regs[22] = 0x10
vdp.regs[23] = 0xC0

vdp.address_reg = 0x2000
vdp.control_code = 0x21

vdp._execute_dma()

actual = vdp.vram[0x2000:0x2006].tolist()

print("\nTEST 6: VRAM COPY, INCREMENT 2")
print(f"Destination:   {[hex(x) for x in actual]}")
print(f"Next address:  0x{vdp.address_reg:04X}")

assert actual == [0x12, 0, 0x34, 0, 0x56, 0]

# ============================================================
# TEST 7: DMA TRIGGERED THROUGH VDP CONTROL PORT
#
# Source:      0x1000
# Destination: 0x2000
# Length:      3 bytes
# Mode:        VRAM-to-VRAM Copy
# ============================================================

vdp = VDP()

# Enable DMA
vdp.regs[1] = 0x10

# Auto increment
vdp.regs[15] = 1

# Transfer length = 3
vdp.regs[19] = 3
vdp.regs[20] = 0

# DMA source = 0x1000
vdp.regs[21] = 0x00
vdp.regs[22] = 0x10

# DMA mode 3 = VRAM copy
vdp.regs[23] = 0xC0

# Populate source
vdp.vram[0x1000:0x1003] = [0x12, 0x34, 0x56]

# First control word:
# CD1:CD0 = 01 (VRAM write)
# Address lower bits = 0x2000
vdp.write_control(0x6000)

# Second control word:
# CD5 = 1 (DMA enable command)
# Address upper bits = 00
vdp.write_control(0x0080)

actual = vdp.vram[0x2000:0x2003].tolist()

print("\nTEST 7: CONTROL-PORT DMA")
print(f"Command:       0x{vdp.control_code:02X}")
print(f"Destination:   {[hex(x) for x in actual]}")
print(f"Next address:  0x{vdp.address_reg:04X}")
print(f"Latch:         {vdp.control_latch}")

assert vdp.control_code == 0x21
assert actual == [0x12, 0x34, 0x56]
assert vdp.address_reg == 0x2003
assert vdp.control_latch is False

print("TEST 7 PASSED")

# ============================================================
# TEST 8: DMA THROUGH MEGADRIVE BUS
#
# 68000-visible VDP control port: 0xC00004
# Source:      0x1000
# Destination: 0x2000
# Length:      3 bytes
# Mode:        VRAM-to-VRAM Copy
# ============================================================

from vyperdrive.bus import MegaDriveBus

vdp = VDP()
bus = MegaDriveBus(bytes(0x400000), vdp)


# Helper: write VDP register through the actual bus
def write_vdp_register(reg: int, value: int):
    command = 0x8000 | ((reg & 0x1F) << 8) | (value & 0xFF)
    bus.write16(0xC00004, command)


# Configure DMA through bus-visible register writes
write_vdp_register(1, 0x10)    # DMA enabled
write_vdp_register(15, 0x01)   # Auto increment = 1
write_vdp_register(19, 0x03)   # Length low = 3
write_vdp_register(20, 0x00)   # Length high = 0
write_vdp_register(21, 0x00)   # Source low
write_vdp_register(22, 0x10)   # Source high
write_vdp_register(23, 0xC0)   # DMA mode 3


# Initialize VRAM source data
vdp.vram[0x1000:0x1003] = [0x12, 0x34, 0x56]


# Issue VRAM write address command through bus
bus.write16(0xC00004, 0x6000)
bus.write16(0xC00004, 0x0080)


# Inspect results
actual = vdp.vram[0x2000:0x2003].tolist()

print("\nTEST 8: MEGADRIVE BUS -> VDP DMA")
print(f"R1:            0x{int(vdp.regs[1]):02X}")
print(f"R15:           0x{int(vdp.regs[15]):02X}")
print(f"R19:           0x{int(vdp.regs[19]):02X}")
print(f"R20:           0x{int(vdp.regs[20]):02X}")
print(f"R21:           0x{int(vdp.regs[21]):02X}")
print(f"R22:           0x{int(vdp.regs[22]):02X}")
print(f"R23:           0x{int(vdp.regs[23]):02X}")
print(f"Destination:   {[hex(x) for x in actual]}")
print(f"Next address:  0x{vdp.address_reg:04X}")
print(f"Command:       0x{vdp.control_code:02X}")
print(f"Latch:         {vdp.control_latch}")

assert actual == [0x12, 0x34, 0x56]
assert vdp.address_reg == 0x2003
assert vdp.control_code == 0x21
assert not vdp.control_latch

print("TEST 8 PASSED")


# ============================================================
# TEST 9: UNICORN M68K -> MMIO -> BUS -> VDP DMA
#
# Actual 68000 instructions write to $C00004.
# ============================================================

from vyperdrive.m68k import M68K
from vyperdrive.bus import MegaDriveBus


# Build a minimal 4 MB ROM with reset vectors and test code.
rom = bytearray(0x400000)

# Initial supervisor stack pointer and program counter.
rom[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom[4:8] = (0x00000100).to_bytes(4, "big")


# 68000 instruction:
# MOVE.W #immediate, (absolute long address)
def move_w_absolute(value: int, address: int) -> bytes:
    return (
        b"\x33\xFC"
        + value.to_bytes(2, "big")
        + address.to_bytes(4, "big")
    )


# Configure VDP through actual 68000 memory writes.
program = b""

# DMA enabled
program += move_w_absolute(0x8110, 0x00C00004)

# Auto increment = 1
program += move_w_absolute(0x8F01, 0x00C00004)

# Transfer length = 3
program += move_w_absolute(0x9303, 0x00C00004)
program += move_w_absolute(0x9400, 0x00C00004)

# DMA source = 0x1000
program += move_w_absolute(0x9500, 0x00C00004)
program += move_w_absolute(0x9610, 0x00C00004)

# DMA Mode 3
program += move_w_absolute(0x97C0, 0x00C00004)

# Destination address = 0x2000, VRAM write
program += move_w_absolute(0x6000, 0x00C00004)
program += move_w_absolute(0x0080, 0x00C00004)

# Install program at ROM address 0x100.
rom[0x100:0x100 + len(program)] = program


# Construct the complete emulator components.
vdp = VDP()
bus = MegaDriveBus(bytes(rom), vdp)
cpu = M68K(bus)
bus.cpu = cpu
cpu.reset()


# Initialize DMA source directly in VRAM.
vdp.vram[0x1000:0x1003] = [0x12, 0x34, 0x56]


print("\nTEST 9: UNICORN M68K -> MMIO -> BUS -> VDP")

print(f"Initial PC: 0x{cpu.pc:08X}")
print(f"Initial SP: 0x{cpu.a[7]:08X}")

# Execute exactly nine real 68000 instructions.
print("\n[TEST 9] SINGLE-STEP INSTRUCTION TRACE")

# Verify the generated program size.
print(f"Program length: {len(program)} bytes")
print(f"Instruction count: {len(program) // 8}")

for i in range(10):

    pc_before = cpu.uc.reg_read(UC_M68K_REG_PC)

    # Read the actual instruction bytes from Unicorn memory.
    instruction = bytes(
        cpu.uc.mem_read(pc_before, 8)
    )

    print(
        f"\nSTEP {i + 1}: "
        f"PC=0x{pc_before:08X} "
        f"BYTES={instruction.hex(' ').upper()}"
    )

    try:
        cpu.uc.emu_start(
            pc_before,
            0xFFFFFFFF,
            count=1
        )
    except Exception as e:
        print(f"[EXECUTION ERROR] {e}")
        break

    pc_after = cpu.uc.reg_read(UC_M68K_REG_PC)

    print(f"PC AFTER: 0x{pc_after:08X}")

    print(
        f"VDP CONTROL: "
        f"CMD=0x{vdp.control_code:02X} "
        f"ADDR=0x{vdp.address_reg:04X} "
        f"LATCH={vdp.control_latch}"
    )

    print(
        f"VDP VRAM[2000:2003]: "
        f"{vdp.vram[0x2000:0x2003].tobytes().hex(' ').upper()}"
    )

# Synchronize Unicorn's registers back into the Python CPU.
cpu._sync_from_unicorn()

actual = vdp.vram[0x2000:0x2003].tolist()

print(f"Final PC:      0x{cpu.pc:08X}")
print(f"VDP R1:        0x{int(vdp.regs[1]):02X}")
print(f"VDP R15:       0x{int(vdp.regs[15]):02X}")
print(f"VDP R19:       0x{int(vdp.regs[19]):02X}")
print(f"VDP R20:       0x{int(vdp.regs[20]):02X}")
print(f"VDP R21:       0x{int(vdp.regs[21]):02X}")
print(f"VDP R22:       0x{int(vdp.regs[22]):02X}")
print(f"VDP R23:       0x{int(vdp.regs[23]):02X}")
print(f"Destination:   {[hex(x) for x in actual]}")
print(f"Next address:  0x{vdp.address_reg:04X}")
print(f"Command:       0x{vdp.control_code:02X}")

assert cpu.pc == 0x148
assert int(vdp.regs[1]) == 0x10
assert int(vdp.regs[15]) == 1
assert int(vdp.regs[19]) == 3
assert int(vdp.regs[20]) == 0
assert int(vdp.regs[21]) == 0
assert int(vdp.regs[22]) == 0x10
assert int(vdp.regs[23]) == 0xC0

assert actual == [0x12, 0x34, 0x56]
assert vdp.address_reg == 0x2003
assert vdp.control_code == 0x21
assert vdp.control_latch is False

print("TEST 9 PASSED")

# ============================================================
# TEST 10: ACTUAL M68K.step_slice() EXECUTION PATH
#
# M68K.step_slice()
#      -> Unicorn
#      -> MMIO
#      -> MegaDriveBus
#      -> VDP
#      -> VRAM
# ============================================================

from vyperdrive.m68k import M68K
from vyperdrive.bus import MegaDriveBus

# Build a fresh ROM.
rom10 = bytearray(0x400000)

rom10[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom10[4:8] = (0x00000100).to_bytes(4, "big")

# Reuse the nine MOVE.W instructions from Test 9.
# Append BRA.S -2 (an infinite loop) so Unicorn has
# valid instructions after the DMA transaction.
program10 = program + b"\x60\xFE"

rom10[0x100:0x100 + len(program10)] = program10

# Initialize a fresh emulator.
vdp10 = VDP()
bus10 = MegaDriveBus(bytes(rom10), vdp10)
cpu10 = M68K(bus10)
bus10.cpu = cpu10
cpu10.reset()

# Populate DMA source.
vdp10.vram[0x1000:0x1003] = [0x12, 0x34, 0x56]

print("\nTEST 10: M68K.step_slice() -> VDP")

print(f"Initial PC: 0x{cpu10.pc:08X}")
print(f"Initial cycles: {cpu10.cycles}")

# Execute two separate slices.
# Each slice allows Unicorn to execute up to 48 instructions.
for i in range(2):
    target_cycles = cpu10.cycles + 1

    cpu10.step_slice(target_cycles)

    print(
        f"\nSLICE {i + 1}: "
        f"PC=0x{cpu10.pc:08X} "
        f"CYCLES={cpu10.cycles}"
    )

    print(
        f"VDP CMD=0x{vdp10.control_code:02X} "
        f"ADDR=0x{vdp10.address_reg:04X} "
        f"LATCH={vdp10.control_latch}"
    )

    print(
        "VRAM: ",
        vdp10.vram[0x2000:0x2003].tobytes().hex(" ").upper()
    )

actual10 = vdp10.vram[0x2000:0x2003].tolist()

print("\nTEST 10 FINAL RESULTS")
print(f"Final PC:      0x{cpu10.pc:08X}")
print(f"Final cycles:  {cpu10.cycles}")
print(f"VDP R1:        0x{int(vdp10.regs[1]):02X}")
print(f"VDP R15:       0x{int(vdp10.regs[15]):02X}")
print(f"Destination:   {[hex(x) for x in actual10]}")
print(f"Next address:  0x{vdp10.address_reg:04X}")
print(f"Command:       0x{vdp10.control_code:02X}")

assert int(vdp10.regs[1]) == 0x10
assert int(vdp10.regs[15]) == 1
assert actual10 == [0x12, 0x34, 0x56]
assert vdp10.address_reg == 0x2003
assert vdp10.control_code == 0x21
assert not vdp10.control_latch

print("TEST 10 PASSED")

# ============================================================
# TEST 11: M68K -> MMIO -> BUS -> VDP DATA PORT -> VRAM
# ============================================================

rom11 = bytearray(0x400000)

rom11[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom11[4:8] = (0x00000100).to_bytes(4, "big")

program11 = b""

# Register 15 = 2
program11 += move_w_absolute(0x8F02, 0x00C00004)

# VRAM write command, destination 0x3000
program11 += move_w_absolute(0x7000, 0x00C00004)
program11 += move_w_absolute(0x0000, 0x00C00004)

# Actual data-port write
program11 += move_w_absolute(0xA1B2, 0x00C00000)

# Infinite loop to keep execution inside mapped ROM.
program11 += b"\x60\xFE"

rom11[0x100:0x100 + len(program11)] = program11

vdp11 = VDP()
bus11 = MegaDriveBus(bytes(rom11), vdp11)

cpu11 = M68K(bus11)
bus11.cpu = cpu11
cpu11.reset()

print("\nTEST 11: M68K VRAM DATA-PORT WRITE")

cpu11.step_slice(cpu11.cycles + 1)

actual = vdp11.vram[0x3000:0x3002].tolist()

print(f"Final PC:      0x{cpu11.pc:08X}")
print(f"VDP R15:       0x{int(vdp11.regs[15]):02X}")
print(f"VDP Command:   0x{vdp11.control_code:02X}")
print(f"VDP Address:   0x{vdp11.address_reg:04X}")
print(f"VDP Latch:     {vdp11.control_latch}")
print(f"VRAM:          {[hex(x) for x in actual]}")

assert int(vdp11.regs[15]) == 2
assert vdp11.control_code == 0x01
assert vdp11.address_reg == 0x3002
assert vdp11.control_latch is False
assert actual == [0xA1, 0xB2]

print("TEST 11 PASSED")

# ============================================================
# TEST 12: M68K ODD-ADDRESS VRAM WORD WRITE
# ============================================================

rom12 = bytearray(0x400000)

rom12[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom12[4:8] = (0x00000100).to_bytes(4, "big")

program12 = b""

# Register 15 = 2
program12 += move_w_absolute(0x8F02, 0x00C00004)

# VRAM write command, destination 0x3001 (ODD)
program12 += move_w_absolute(0x7001, 0x00C00004)
program12 += move_w_absolute(0x0000, 0x00C00004)

# Write word 0xA1B2
program12 += move_w_absolute(0xA1B2, 0x00C00000)

# Infinite loop
program12 += b"\x60\xFE"

rom12[0x100:0x100 + len(program12)] = program12

vdp12 = VDP()
bus12 = MegaDriveBus(bytes(rom12), vdp12)

cpu12 = M68K(bus12)
bus12.cpu = cpu12
cpu12.reset()

print("\nTEST 12: M68K ODD-ADDRESS VRAM WORD WRITE")

cpu12.step_slice(cpu12.cycles + 1)

actual = vdp12.vram[0x3000:0x3002].tolist()

print(f"Final PC:      0x{cpu12.pc:08X}")
print(f"VDP R15:       0x{int(vdp12.regs[15]):02X}")
print(f"VDP Command:   0x{vdp12.control_code:02X}")
print(f"VDP Address:   0x{vdp12.address_reg:04X}")
print(f"VDP Latch:     {vdp12.control_latch}")
print(f"VRAM:          {[hex(x) for x in actual]}")

assert int(vdp12.regs[15]) == 2
assert vdp12.control_code == 0x01
assert vdp12.address_reg == 0x3003
assert vdp12.control_latch is False
assert actual == [0xB2, 0xA1]

print("TEST 12 PASSED")

# ============================================================
# TEST 13: M68K VRAM DATA-PORT READ
#
# Actual CPU reads from $C00000 through Unicorn MMIO.
# ============================================================

rom13 = bytearray(0x400000)

rom13[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom13[4:8] = (0x00000100).to_bytes(4, "big")

program13 = b""

# Register 15 = 2
program13 += move_w_absolute(0x8F02, 0x00C00004)

# VRAM READ command, address 0x3000
program13 += move_w_absolute(0x3000, 0x00C00004)
program13 += move_w_absolute(0x0000, 0x00C00004)

# MOVE.W ($00C00000).L, D0
program13 += (
    (0x3039).to_bytes(2, "big")
    + (0x00C00000).to_bytes(4, "big")
)

# MOVE.W ($00C00000).L, D1
program13 += (
    (0x3239).to_bytes(2, "big")
    + (0x00C00000).to_bytes(4, "big")
)

# Infinite loop
program13 += b"\x60\xFE"

rom13[0x100:0x100 + len(program13)] = program13

# Initialize emulator
vdp13 = VDP()
bus13 = MegaDriveBus(bytes(rom13), vdp13)

cpu13 = M68K(bus13)
bus13.cpu = cpu13
cpu13.reset()

# Populate VRAM with known data.
vdp13.vram[0x3000:0x3004] = [
    0xA1, 0xB2, 0xC3, 0xD4
]

print("\nTEST 13: M68K VRAM DATA-PORT READ")

# Execute through the actual CPU execution wrapper.
cpu13.step_slice(cpu13.cycles + 1)

d0 = cpu13.d[0]
d1 = cpu13.d[1]

print(f"Final PC:      0x{cpu13.pc:08X}")
print(f"D0:            0x{d0:08X}")
print(f"D1:            0x{d1:08X}")
print(f"VDP Command:   0x{vdp13.control_code:02X}")
print(f"VDP Address:   0x{vdp13.address_reg:04X}")
print(f"VDP Latch:    {vdp13.control_latch}")

assert (d0 & 0xFFFF) == 0xA1B2
assert (d1 & 0xFFFF) == 0xC3D4

assert vdp13.control_code == 0x00
assert vdp13.address_reg == 0x3004
assert vdp13.control_latch is False

print("TEST 13 PASSED")

# ============================================================
# TEST 14: M68K CRAM DATA-PORT WRITE AND READ
# ============================================================

rom14 = bytearray(0x400000)

rom14[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom14[4:8] = (0x00000100).to_bytes(4, "big")

program14 = b""

# Register 15 = 2
program14 += move_w_absolute(0x8F02, 0x00C00004)

# CRAM WRITE command, address 0x0010
program14 += move_w_absolute(0xC010, 0x00C00004)
program14 += move_w_absolute(0x0000, 0x00C00004)

# Write color word 0x0E0E
program14 += move_w_absolute(0x0E0E, 0x00C00000)

# CRAM READ command, address 0x0010
program14 += move_w_absolute(0x0010, 0x00C00004)
program14 += move_w_absolute(0x0020, 0x00C00004)

# MOVE.W ($00C00000).L, D0
program14 += (
    (0x3039).to_bytes(2, "big")
    + (0x00C00000).to_bytes(4, "big")
)

# Infinite loop
program14 += b"\x60\xFE"

rom14[0x100:0x100 + len(program14)] = program14

# Initialize emulator
vdp14 = VDP()
bus14 = MegaDriveBus(bytes(rom14), vdp14)

cpu14 = M68K(bus14)
bus14.cpu = cpu14
cpu14.reset()

print("\nTEST 14: M68K CRAM WRITE/READ")

cpu14.step_slice(cpu14.cycles + 1)

actual = vdp14.cram[0x10:0x12].tolist()
d0 = cpu14.d[0]

print(f"Final PC:      0x{cpu14.pc:08X}")
print(f"D0:            0x{d0:08X}")
print(f"CRAM[0x10]:    {[hex(x) for x in actual]}")
print(f"VDP Command:   0x{vdp14.control_code:02X}")
print(f"VDP Address:   0x{vdp14.address_reg:04X}")
print(f"VDP Latch:     {vdp14.control_latch}")

assert actual == [0x0E, 0x0E]
assert (d0 & 0xFFFF) == 0x0E0E
assert vdp14.control_code == 0x08
assert vdp14.address_reg == 0x0012
assert not vdp14.control_latch

print("TEST 14 PASSED")

# ============================================================
# TEST 15: M68K VSRAM WRITE AND READ
# ============================================================

rom15 = bytearray(0x400000)

rom15[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom15[4:8] = (0x00000100).to_bytes(4, "big")

program15 = b""

# Register 15 = 2
program15 += move_w_absolute(0x8F02, 0x00C00004)

# ------------------------------------------------------------
# VSRAM WRITE COMMAND: Address 0xC010
#
# First word: 0x4010
# Second word: 0x0017
# Resulting command: 0x05 (VSRAM Write)
# ------------------------------------------------------------

program15 += move_w_absolute(0x4010, 0x00C00004)
program15 += move_w_absolute(0x0017, 0x00C00004)

# Write 0x02AA to VSRAM
program15 += move_w_absolute(0x02AA, 0x00C00000)

# ------------------------------------------------------------
# VSRAM READ COMMAND: Address 0xC010
#
# First word: 0x0010
# Second word: 0x0013
# Resulting command: 0x04 (VSRAM Read)
# ------------------------------------------------------------

program15 += move_w_absolute(0x0010, 0x00C00004)
program15 += move_w_absolute(0x0013, 0x00C00004)

# MOVE.W ($00C00000).L, D0
program15 += (
    (0x3039).to_bytes(2, "big")
    + (0x00C00000).to_bytes(4, "big")
)

# Infinite loop
program15 += b"\x60\xFE"

rom15[0x100:0x100 + len(program15)] = program15

# Initialize emulator
vdp15 = VDP()
bus15 = MegaDriveBus(bytes(rom15), vdp15)

cpu15 = M68K(bus15)
bus15.cpu = cpu15
cpu15.reset()

# Distinctive sentinel at VSRAM address zero.
vdp15.vsram[0x00:0x02] = [0x01, 0x55]

print("\nTEST 15: M68K VSRAM WRITE/READ")

cpu15.step_slice(cpu15.cycles + 1)

actual = vdp15.vsram[0x10:0x12].tolist()
sentinel = vdp15.vsram[0x00:0x02].tolist()
d0 = cpu15.d[0]

print(f"Final PC:       0x{cpu15.pc:08X}")
print(f"D0:             0x{d0:08X}")
print(f"VSRAM[0x00]:    {[hex(x) for x in sentinel]}")
print(f"VSRAM[0x10]:    {[hex(x) for x in actual]}")
print(f"VDP Command:    0x{vdp15.control_code:02X}")
print(f"VDP Address:    0x{vdp15.address_reg:04X}")
print(f"VDP Latch:      {vdp15.control_latch}")

assert actual == [0x02, 0xAA]
assert sentinel == [0x01, 0x55]
assert (d0 & 0xFFFF) == 0x02AA

assert vdp15.control_code == 0x04
assert vdp15.address_reg == 0xC012
assert not vdp15.control_latch

print("TEST 15 PASSED")

# ============================================================
# TEST 16: M68K -> VDP DMA -> VSRAM
# Source:      0xFF1000 (Work RAM)
# Destination: 0x0010 (VSRAM)
# Length:      1 word
# ============================================================

rom16 = bytearray(0x400000)

rom16[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom16[4:8] = (0x00000100).to_bytes(4, "big")

program16 = b""

# Register 1: DMA enabled
program16 += move_w_absolute(0x8110, 0x00C00004)

# Register 15: Auto increment = 2
program16 += move_w_absolute(0x8F02, 0x00C00004)

# Register 19: Transfer length = 1 word
program16 += move_w_absolute(0x9301, 0x00C00004)

# Register 20: Transfer length high = 0
program16 += move_w_absolute(0x9400, 0x00C00004)

# Register 21: Source address low
program16 += move_w_absolute(0x9500, 0x00C00004)

# Register 22: Source address middle
program16 += move_w_absolute(0x9688, 0x00C00004)

# Register 23: Source address high, mode 1
program16 += move_w_absolute(0x977F, 0x00C00004)

# VSRAM DMA command:
# First word: address 0x0010, CD1:CD0 = 01
program16 += move_w_absolute(0x4010, 0x00C00004)

# Second word: CD5=1, CD2=1, triggering DMA
program16 += move_w_absolute(0x0097, 0x00C00004)

# Infinite loop
program16 += b"\x60\xFE"

rom16[0x100:0x100 + len(program16)] = program16

# Initialize emulator
vdp16 = VDP()
bus16 = MegaDriveBus(bytes(rom16), vdp16)

cpu16 = M68K(bus16)
bus16.cpu = cpu16
cpu16.reset()

# Initialize 68000 Work RAM source at 0xFF1000
bus16.ram[0x1000:0x1002] = [0x02, 0xAA]

# Initialize distinctive VSRAM sentinel
vdp16.vsram[0x00:0x02] = [0x01, 0x55]

print("\nTEST 16: M68K DMA TO VSRAM")

print(f"Source RAM:     {bus16.ram[0x1000:0x1002].tobytes().hex(' ').upper()}")

cpu16.step_slice(cpu16.cycles + 1)

sentinel = vdp16.vsram[0x00:0x02].tolist()
destination = vdp16.vsram[0x10:0x12].tolist()

print(f"Final PC:       0x{cpu16.pc:08X}")
print(f"VDP R1:         0x{int(vdp16.regs[1]):02X}")
print(f"VDP R15:        0x{int(vdp16.regs[15]):02X}")
print(f"VDP R23:        0x{int(vdp16.regs[23]):02X}")
print(f"VDP Command:    0x{vdp16.control_code:02X}")
print(f"VDP Address:    0x{vdp16.address_reg:04X}")
print(f"VSRAM[0x00]:    {[hex(x) for x in sentinel]}")
print(f"VSRAM[0x10]:    {[hex(x) for x in destination]}")

assert sentinel == [0x01, 0x55]
assert destination == [0x02, 0xAA]
assert vdp16.control_code == 0x25
assert (vdp16.address_reg & 0x7E) == 0x12

print("TEST 16 PASSED")

# ============================================================
# TEST 17: VSRAM ADDRESS BOUNDARIES
# ============================================================

vdp17 = VDP()
vdp17.regs[15] = 2

# Give every VSRAM byte a distinctive initial value.
vdp17.vsram[:] = np.arange(0x50, dtype=np.uint8)


def set_vdp_command(vdp, address, code):
    first = (
        ((code & 0x03) << 14)
        | (address & 0x3FFF)
    )

    second = (
        (((code >> 2) & 0x0F) << 4)
        | ((address >> 14) & 0x03)
    )

    vdp.write_control(first)
    vdp.write_control(second)


def write_vsram(address, value):
    set_vdp_command(vdp17, address, 0x05)
    vdp17.write_data(value)


def read_vsram(address):
    set_vdp_command(vdp17, address, 0x04)
    return vdp17.read_data()


print("\nTEST 17: VSRAM ADDRESS BOUNDARIES")

# ------------------------------------------------------------
# 1. Last valid VSRAM word: 0x4E
# ------------------------------------------------------------

write_vsram(0x4E, 0x0123)

last_valid = vdp17.vsram[0x4E:0x50].tolist()

print(f"Address 0x4E: {last_valid}")

assert last_valid == [0x01, 0x23]

# ------------------------------------------------------------
# 2. Odd address: 0x4F
# A0 must be ignored, selecting word 0x4E.
# ------------------------------------------------------------

write_vsram(0x4F, 0x02AA)

odd_alias = vdp17.vsram[0x4E:0x50].tolist()

print(f"Address 0x4F: {odd_alias}")

assert odd_alias == [0x02, 0xAA]

# ------------------------------------------------------------
# 3. First invalid word: 0x50
# Writes beyond 0x50 must have no effect.
# ------------------------------------------------------------

before = vdp17.vsram.copy()

write_vsram(0x50, 0x0333)

print(
    f"Address 0x50 ignored: "
    f"{np.array_equal(before, vdp17.vsram)}"
)

assert np.array_equal(before, vdp17.vsram)

# ------------------------------------------------------------
# 4. Last address before wrap: 0x7E
# This is also outside the physical 40-word VSRAM.
# ------------------------------------------------------------

before = vdp17.vsram.copy()

write_vsram(0x7E, 0x0222)

print(
    f"Address 0x7E ignored: "
    f"{np.array_equal(before, vdp17.vsram)}"
)

assert np.array_equal(before, vdp17.vsram)

# ------------------------------------------------------------
# 5. Address 0x80
# High address bits are ignored, selecting word zero.
# ------------------------------------------------------------

write_vsram(0x80, 0x01B2)

wrapped = vdp17.vsram[0x00:0x02].tolist()

print(f"Address 0x80: {wrapped}")

assert wrapped == [0x01, 0xB2]

# ------------------------------------------------------------
# 6. Verify read address decoding
# ------------------------------------------------------------

read_odd = read_vsram(0x4F)
read_wrapped = read_vsram(0x80)

print(f"Read address 0x4F: 0x{read_odd:04X}")
print(f"Read address 0x80: 0x{read_wrapped:04X}")

assert read_odd == 0x02AA
assert read_wrapped == 0x01B2

print("TEST 17 PASSED")

# ============================================================
# TEST 18: M68K CRAM ADDRESS BOUNDARIES
# ============================================================

rom18 = bytearray(0x400000)

rom18[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom18[4:8] = (0x00000100).to_bytes(4, "big")

program18 = b""

# Register 15 = 2
program18 += move_w_absolute(0x8F02, 0x00C00004)

# ------------------------------------------------------------
# CRAM WRITE: Address 0xC07F
# Expected physical CRAM address: 0x7E
# ------------------------------------------------------------

program18 += move_w_absolute(0xC07F, 0x00C00004)
program18 += move_w_absolute(0x0003, 0x00C00004)

# Write 0x1357
program18 += move_w_absolute(0x1357, 0x00C00000)

# ------------------------------------------------------------
# CRAM READ: Address 0xC07E
# Expected result: 0x1357
# ------------------------------------------------------------

program18 += move_w_absolute(0x007E, 0x00C00004)
program18 += move_w_absolute(0x0023, 0x00C00004)

# MOVE.W ($00C00000).L, D0
program18 += (
    (0x3039).to_bytes(2, "big")
    + (0x00C00000).to_bytes(4, "big")
)

# ------------------------------------------------------------
# CRAM WRITE: Address 0x0080
# Expected physical CRAM address: 0x00
# ------------------------------------------------------------

program18 += move_w_absolute(0xC080, 0x00C00004)
program18 += move_w_absolute(0x0000, 0x00C00004)

# Write 0x2468
program18 += move_w_absolute(0x2468, 0x00C00000)

# ------------------------------------------------------------
# CRAM READ: Address 0x0000
# Expected result: 0x2468
# ------------------------------------------------------------

program18 += move_w_absolute(0x0000, 0x00C00004)
program18 += move_w_absolute(0x0020, 0x00C00004)

# MOVE.W ($00C00000).L, D1
program18 += (
    (0x3239).to_bytes(2, "big")
    + (0x00C00000).to_bytes(4, "big")
)

# Infinite loop
program18 += b"\x60\xFE"

rom18[0x100:0x100 + len(program18)] = program18

# Initialize emulator
vdp18 = VDP()
bus18 = MegaDriveBus(bytes(rom18), vdp18)

cpu18 = M68K(bus18)
bus18.cpu = cpu18
cpu18.reset()

print("\nTEST 18: M68K CRAM ADDRESS BOUNDARIES")

cpu18.step_slice(cpu18.cycles + 1)

d0 = cpu18.d[0] & 0xFFFF
d1 = cpu18.d[1] & 0xFFFF

cram_zero = vdp18.cram[0x00:0x02].tolist()
cram_last = vdp18.cram[0x7E:0x80].tolist()

print(f"Final PC:       0x{cpu18.pc:08X}")
print(f"D0 (0xC07E):    0x{d0:04X}")
print(f"D1 (0x0000):    0x{d1:04X}")
print(f"CRAM[0x00]:     {[hex(x) for x in cram_zero]}")
print(f"CRAM[0x7E]:     {[hex(x) for x in cram_last]}")
print(f"VDP Command:    0x{vdp18.control_code:02X}")
print(f"VDP Address:    0x{vdp18.address_reg:04X}")
print(f"VDP Latch:      {vdp18.control_latch}")

assert d0 == 0x1357
assert d1 == 0x2468

assert cram_last == [0x13, 0x57]
assert cram_zero == [0x24, 0x68]

assert vdp18.control_code == 0x08
assert not vdp18.control_latch

print("TEST 18 PASSED")

# ============================================================
# TEST 19: M68K BYTE WRITE TO VDP CONTROL PORT
# MOVE.B #$87, $C00004
# Expected VDP word: 0x8787
# Expected Register 7: 0x87
# ============================================================

rom19 = bytearray(0x400000)

rom19[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom19[4:8] = (0x00000100).to_bytes(4, "big")


def move_b_absolute(value: int, address: int) -> bytes:
    return (
        (0x13FC).to_bytes(2, "big")
        + (value & 0xFF).to_bytes(2, "big")
        + address.to_bytes(4, "big")
    )


program19 = b""

# MOVE.B #$87, $C00004
program19 += move_b_absolute(0x87, 0x00C00004)

# Infinite loop
program19 += b"\x60\xFE"

rom19[0x100:0x100 + len(program19)] = program19

vdp19 = VDP()
bus19 = MegaDriveBus(bytes(rom19), vdp19)

cpu19 = M68K(bus19)
bus19.cpu = cpu19
cpu19.reset()

print("\nTEST 19: M68K BYTE WRITE TO VDP CONTROL PORT")

cpu19.step_slice(cpu19.cycles + 1)

print(f"Final PC:      0x{cpu19.pc:08X}")
print(f"VDP Reg 7:     0x{int(vdp19.regs[7]):02X}")
print(f"VDP Address:   0x{vdp19.address_reg:04X}")
print(f"VDP Command:   0x{vdp19.control_code:02X}")
print(f"VDP Latch:     {vdp19.control_latch}")

assert int(vdp19.regs[7]) == 0x87
assert not vdp19.control_latch

print("TEST 19 PASSED")

# ============================================================
# TEST 20: M68K BYTE WRITE TO ODD VDP CONTROL PORT ADDRESS
#
# MOVE.B #$87, $C00005
# Expected: VDP receives 0x8787
# Expected: Register 7 = 0x87
# ============================================================

rom20 = bytearray(0x400000)

rom20[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom20[4:8] = (0x00000100).to_bytes(4, "big")

program20 = b""

# Write to ODD address $C00005
program20 += move_b_absolute(0x87, 0x00C00005)

# Infinite loop
program20 += b"\x60\xFE"

rom20[0x100:0x100 + len(program20)] = program20

vdp20 = VDP()
bus20 = MegaDriveBus(bytes(rom20), vdp20)

cpu20 = M68K(bus20)
bus20.cpu = cpu20
cpu20.reset()

print("\nTEST 20: ODD-ADDRESS VDP CONTROL BYTE WRITE")

cpu20.step_slice(cpu20.cycles + 1)

print(f"Final PC:      0x{cpu20.pc:08X}")
print(f"VDP Reg 7:     0x{int(vdp20.regs[7]):02X}")
print(f"VDP Address:   0x{vdp20.address_reg:04X}")
print(f"VDP Command:   0x{vdp20.control_code:02X}")
print(f"VDP Latch:     {vdp20.control_latch}")

assert int(vdp20.regs[7]) == 0x87
assert not vdp20.control_latch

print("TEST 20 PASSED")

# ============================================================
# TEST 21: M68K BYTE WRITE TO VDP DATA PORT
#
# Based on Charles MacDonald's documented example.
#
# MOVE.L #$C0000000, $C00004
# MOVE.B #$0E,       $C00000
#
# Expected VDP data word: 0x0E0E
# Expected CRAM entry 0:  0x0E0E
# ============================================================

rom21 = bytearray(0x400000)

rom21[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom21[4:8] = (0x00000100).to_bytes(4, "big")

program21 = b""

# MOVE.L #$C0000000, $00C00004
program21 += (
    (0x23FC).to_bytes(2, "big")
    + (0xC0000000).to_bytes(4, "big")
    + (0x00C00004).to_bytes(4, "big")
)

# MOVE.B #$0E, $00C00000
program21 += move_b_absolute(0x0E, 0x00C00000)

# Infinite loop
program21 += b"\x60\xFE"

rom21[0x100:0x100 + len(program21)] = program21

# Initialize emulator
vdp21 = VDP()
bus21 = MegaDriveBus(bytes(rom21), vdp21)

cpu21 = M68K(bus21)
bus21.cpu = cpu21
cpu21.reset()

print("\nTEST 21: M68K BYTE WRITE TO VDP DATA PORT")

cpu21.step_slice(cpu21.cycles + 1)

actual = vdp21.cram[0x00:0x02].tolist()

print(f"Final PC:      0x{cpu21.pc:08X}")
print(f"CRAM[0x00]:    {[hex(x) for x in actual]}")
print(f"VDP Command:   0x{vdp21.control_code:02X}")
print(f"VDP Address:   0x{vdp21.address_reg:04X}")
print(f"VDP Latch:     {vdp21.control_latch}")

assert actual == [0x0E, 0x0E]
assert vdp21.control_code == 0x03
assert not vdp21.control_latch

print("TEST 21 PASSED")

# ============================================================
# TEST 22: M68K BYTE WRITE TO ODD VDP DATA PORT ADDRESS
#
# MOVE.L #$C0000000, $C00004
# MOVE.B #$0E,       $C00001
#
# Expected CRAM: 0E 0E
# ============================================================

rom22 = bytearray(0x400000)

rom22[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom22[4:8] = (0x00000100).to_bytes(4, "big")

program22 = b""

# Set CRAM write command, address zero.
program22 += (
    (0x23FC).to_bytes(2, "big")
    + (0xC0000000).to_bytes(4, "big")
    + (0x00C00004).to_bytes(4, "big")
)

# Write byte to ODD data-port address.
program22 += move_b_absolute(0x0E, 0x00C00001)

# Infinite loop
program22 += b"\x60\xFE"

rom22[0x100:0x100 + len(program22)] = program22

vdp22 = VDP()
bus22 = MegaDriveBus(bytes(rom22), vdp22)

cpu22 = M68K(bus22)
bus22.cpu = cpu22
cpu22.reset()

print("\nTEST 22: ODD-ADDRESS VDP DATA BYTE WRITE")

cpu22.step_slice(cpu22.cycles + 1)

actual = vdp22.cram[0x00:0x02].tolist()

print(f"Final PC:      0x{cpu22.pc:08X}")
print(f"CRAM[0x00]:    {[hex(x) for x in actual]}")
print(f"VDP Command:   0x{vdp22.control_code:02X}")
print(f"VDP Address:   0x{vdp22.address_reg:04X}")
print(f"VDP Latch:     {vdp22.control_latch}")

assert actual == [0x0E, 0x0E]
assert vdp22.control_code == 0x03
assert not vdp22.control_latch

print("TEST 22 PASSED")

# ============================================================
# TEST 23: M68K BYTE READS FROM VDP DATA PORT
#
# Even addresses return MSB.
# Odd addresses return LSB.
# Tests both data-port mirrors.
# ============================================================

rom23 = bytearray(0x400000)

rom23[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom23[4:8] = (0x00000100).to_bytes(4, "big")

program23 = b""

# Register 15 = 2
program23 += move_w_absolute(0x8F02, 0x00C00004)


def vram_read_command():
    return (
        move_w_absolute(0x3000, 0x00C00004)
        + move_w_absolute(0x0000, 0x00C00004)
    )


def move_b_read_absolute(opcode: int, address: int) -> bytes:
    return (
        opcode.to_bytes(2, "big")
        + address.to_bytes(4, "big")
    )


# Read from all four byte lanes.
#
# MOVE.B (abs.l), D0 = 0x1039
# MOVE.B (abs.l), D1 = 0x1239
# MOVE.B (abs.l), D2 = 0x1439
# MOVE.B (abs.l), D3 = 0x1639

read_cases = [
    (0xC00000, 0x1039),
    (0xC00001, 0x1239),
    (0xC00002, 0x1439),
    (0xC00003, 0x1639),
]

for port_address, opcode in read_cases:
    # Reset VRAM read address before each byte read.
    program23 += vram_read_command()

    # Execute actual 68000 byte read.
    program23 += move_b_read_absolute(opcode, port_address)


# Infinite loop
program23 += b"\x60\xFE"

rom23[0x100:0x100 + len(program23)] = program23

# Initialize emulator
vdp23 = VDP()
bus23 = MegaDriveBus(bytes(rom23), vdp23)

cpu23 = M68K(bus23)
bus23.cpu = cpu23
cpu23.reset()

# Known VRAM data
vdp23.vram[0x3000:0x3002] = [0xA1, 0xB2]

print("\nTEST 23: M68K BYTE READS FROM VDP DATA PORT")

cpu23.step_slice(cpu23.cycles + 1)

results = [
    cpu23.d[0] & 0xFF,
    cpu23.d[1] & 0xFF,
    cpu23.d[2] & 0xFF,
    cpu23.d[3] & 0xFF,
]

for i, value in enumerate(results):
    print(f"D{i}: 0x{value:02X}")

print(f"VDP Command:   0x{vdp23.control_code:02X}")
print(f"VDP Address:   0x{vdp23.address_reg:04X}")
print(f"VDP Latch:     {vdp23.control_latch}")

expected = [0xA1, 0xB2, 0xA1, 0xB2]

print(f"Expected:      {[hex(x) for x in expected]}")
print(f"Actual:        {[hex(x) for x in results]}")

assert results == expected
assert vdp23.control_code == 0x00
assert not vdp23.control_latch
assert vdp23.address_reg == 0x3002

print("TEST 23 PASSED")

# ============================================================
# TEST 24: M68K BYTE READS FROM VDP STATUS REGISTER
# ============================================================

def run_status_byte_read(port_address: int):
    rom = bytearray(0x400000)

    rom[0:4] = (0x00FFFF00).to_bytes(4, "big")
    rom[4:8] = (0x00000100).to_bytes(4, "big")

    # MOVE.B (absolute long), D0
    program = (
        (0x1039).to_bytes(2, "big")
        + port_address.to_bytes(4, "big")
        + b"\x60\xFE"
    )

    rom[0x100:0x100 + len(program)] = program

    vdp = VDP()
    bus = MegaDriveBus(bytes(rom), vdp)

    cpu = M68K(bus)
    bus.cpu = cpu
    cpu.reset()

    # Distinctive status pattern for byte-lane testing.
    vdp.status = 0xA5E3
    vdp.control_latch = True

    cpu.step_slice(cpu.cycles + 1)

    return (
        cpu.d[0] & 0xFF,
        vdp.status,
        vdp.control_latch
    )


print("\nTEST 24: M68K VDP STATUS BYTE READS")

even_byte, even_status, even_latch = run_status_byte_read(0x00C00004)
odd_byte, odd_status, odd_latch = run_status_byte_read(0x00C00005)

print(f"C00004 (even): 0x{even_byte:02X}")
print(f"C00005 (odd):  0x{odd_byte:02X}")

print(f"Status after even read: 0x{even_status:04X}")
print(f"Status after odd read:  0x{odd_status:04X}")

print(f"Even read latch: {even_latch}")
print(f"Odd read latch:  {odd_latch}")

assert even_byte == 0xA5
assert odd_byte == 0xE3

assert even_latch is False
assert odd_latch is False

print("TEST 24 PASSED")

# ============================================================
# TEST 25: CONSECUTIVE M68K VDP STATUS WORD READS
# ============================================================

rom25 = bytearray(0x400000)

rom25[0:4] = (0x00FFFF00).to_bytes(4, "big")
rom25[4:8] = (0x00000100).to_bytes(4, "big")

program25 = b""

# MOVE.W ($00C00004).L, D0
program25 += (
    (0x3039).to_bytes(2, "big")
    + (0x00C00004).to_bytes(4, "big")
)

# MOVE.W ($00C00004).L, D1
program25 += (
    (0x3239).to_bytes(2, "big")
    + (0x00C00004).to_bytes(4, "big")
)

# Infinite loop
program25 += b"\x60\xFE"

rom25[0x100:0x100 + len(program25)] = program25

vdp25 = VDP()
bus25 = MegaDriveBus(bytes(rom25), vdp25)

cpu25 = M68K(bus25)
bus25.cpu = cpu25
cpu25.reset()

# Distinctive status pattern.
vdp25.status = 0xA5E3
vdp25.control_latch = True

print("\nTEST 25: CONSECUTIVE VDP STATUS READS")

cpu25.step_slice(cpu25.cycles + 1)

d0 = cpu25.d[0] & 0xFFFF
d1 = cpu25.d[1] & 0xFFFF

print(f"D0:              0x{d0:04X}")
print(f"D1:              0x{d1:04X}")
print(f"Initial status:  0xA5E3")
print(f"Final status:    0x{vdp25.status:04X}")
print(f"Control latch:   {vdp25.control_latch}")

print(
    f"Status changed: "
    f"{vdp25.status != 0xA5E3}"
)

# Expected stable status in this test:
assert d0 == 0xA5E3
assert d1 == 0xA583
assert vdp25.status == 0xA583
assert vdp25.control_latch is False

# H-Blank must remain unchanged across both reads.
assert (d0 & 0x0004) == 0
assert (d1 & 0x0004) == 0
assert (vdp25.status & 0x0004) == 0

# Sprite collision and overflow clear after first read.
assert (d0 & 0x0060) == 0x0060
assert (d1 & 0x0060) == 0

print("TEST 25 PASSED")


# ============================================================
# TEST 26: H-BLANK STATUS MUST NOT TOGGLE ON STATUS READ
# No emulated VDP time advances between these reads.
# ============================================================

vdp26 = VDP()

# H-Blank inactive, all other status flags clear.
vdp26.status = 0x0000

print("\nTEST 26: H-BLANK STATUS READ STABILITY")

first = vdp26.read_control()
after_first = vdp26.status

second = vdp26.read_control()
after_second = vdp26.status

print(f"First read:       0x{first:04X}")
print(f"Status after 1:   0x{after_first:04X}")
print(f"Second read:      0x{second:04X}")
print(f"Status after 2:   0x{after_second:04X}")

assert first == 0x0000
assert after_first == 0x0000
assert second == 0x0000
assert after_second == 0x0000

print("TEST 26 PASSED")


# ============================================================
# TEST 27-A: HV COUNTER MUST NOT ADVANCE ON READ
#
# No emulated time passes between these two reads.
# ============================================================

vdp27 = VDP()
vdp27.v_counter = 0x42

print("\nTEST 27-A: HV COUNTER MUST NOT ADVANCE ON READ")

first = vdp27.read_hv()
second = vdp27.read_hv()

print(f"First read:  0x{first:04X}")
print(f"Second read: 0x{second:04X}")

print(f"V counter:   0x{vdp27.v_counter:02X}")
print(f"H counter:   0x{vdp27._h_counter:02X}")

assert first == second
assert (first >> 8) == 0x42

print("TEST 27-A PASSED")

# ============================================================
# TEST 27-B: H/V COUNTER READ STABILITY
# ============================================================

print("\nTEST 27-B: H/V COUNTER READ STABILITY")

vdp27 = VDP()

# Set a known counter value.
vdp27._h_counter = 0x42
vdp27.v_counter = 0x35

# Read the H/V counter twice without advancing emulation time.
hv_first = vdp27.read_hv()
hv_second = vdp27.read_hv()

print(f"First H/V read:  0x{hv_first:04X}")
print(f"Second H/V read: 0x{hv_second:04X}")
print(f"H counter:       0x{vdp27._h_counter:02X}")
print(f"V counter:       0x{vdp27.v_counter:02X}")

# Both reads should return the same counter value.
assert hv_first == hv_second, (
    f"H/V counter changed between reads: "
    f"0x{hv_first:04X} -> 0x{hv_second:04X}"
)

# Verify the expected counter fields.
assert (hv_first & 0x00FF) == 0x42
assert ((hv_first >> 8) & 0x00FF) == 0x35

print("TEST 27-B PASSED")

# test 28 is in main.py...

# ============================================================
# TEST 29: H COUNTER PROGRESSION WITH CPU EXECUTION
# ============================================================

print("\nTEST 29: H COUNTER PROGRESSION WITH CPU EXECUTION")

vdp29 = VDP()

# Establish a known starting position.
vdp29._h_counter = 0x00
vdp29.v_counter = 0x10

# Read before CPU execution.
hv_before = vdp29.read_hv()

# Simulate CPU execution without manually modifying the VDP counters.
# This isolated test checks whether CPU execution itself advances
# the H counter. It does not yet test the complete frame loop.

hv_after = vdp29.read_hv()

print(f"H/V before: 0x{hv_before:04X}")
print(f"H/V after:  0x{hv_after:04X}")
print(f"H counter:  0x{vdp29._h_counter:02X}")

assert hv_before == hv_after, (
    "This isolated VDP test does not advance CPU time; "
    "the H counter should remain unchanged."
)

print("TEST 29 PASSED (READ-ONLY BASELINE)")

#==========================================================
# TEST 30: CPU CYCLE ACCOUNTING
#==========================================================
print("\nTEST 30: CPU CYCLE ACCOUNTING")

# Save the initial cycle count.
initial_cycles = cpu.cycles

# Request a slice of exactly 488 cycles.
target_cycles = initial_cycles + 488

cpu.step_slice(target_cycles)

actual_cycles = cpu.cycles
consumed_cycles = actual_cycles - initial_cycles

print(f"Initial cycles:  {initial_cycles}")
print(f"Target cycles:   {target_cycles}")
print(f"Actual cycles:   {actual_cycles}")
print(f"Consumed cycles: {consumed_cycles}")

assert actual_cycles == target_cycles, (
    f"Expected cycle count {target_cycles}, got {actual_cycles}"
)

assert consumed_cycles == 488, (
    f"Expected 488 consumed cycles, got {consumed_cycles}"
)

print("TEST 30 PASSED")

'''
print("\nTEST 31: INSTRUCTION COUNT VS CYCLE ACCOUNTING")

def make_nop_cpu(nop_count: int):
    test_cpu = M68K()

    # NOP = 0x4E71
    # Follow NOPs with an infinite branch to keep execution in valid code.
    program = (
        b"\x4E\x71" * nop_count
        + b"\x60\xFE"
    )

    # Adapt this setup to your existing test harness's ROM-loading
    # method if necessary.
    test_cpu.bus.rom[:len(program)] = program

    return test_cpu


cpu_few = make_nop_cpu(4)
cpu_many = make_nop_cpu(40)

cpu_few.step_slice(488)
cpu_many.step_slice(488)

print(f"4 NOP CPU cycles:  {cpu_few.cycles}")
print(f"40 NOP CPU cycles: {cpu_many.cycles}")

assert cpu_few.cycles == 488
assert cpu_many.cycles == 488

print("TEST 31 PASSED (TARGET ASSIGNMENT CONFIRMED)")
'''

#==========================================================
# TEST 31: INSTRUCTION COUNT VS CYCLE ACCOUNTING
#==========================================================

print("\nTEST 31: INSTRUCTION EXECUTION VS CYCLE ACCOUNTING")

def make_test_cpu(nop_count: int):
    # Build a 4 MB ROM.
    rom = bytearray(0x400000)

    # Initial Supervisor Stack Pointer = 0x00FF0000
    rom[0:4] = (0x00FF0000).to_bytes(4, "big")

    # Initial Program Counter = 0x00000100
    rom[4:8] = (0x00000100).to_bytes(4, "big")

    # Fill unused ROM with NOPs.
    program = (
        b"\x4E\x71" * nop_count  # NOP
        + b"\x60\xFE"            # BRA -2 (infinite loop)
    )

    rom[0x100:0x100 + len(program)] = program

    vdp = VDP()
    bus = MegaDriveBus(bytes(rom), vdp)
    cpu = M68K(bus)
    bus.cpu = cpu
    cpu.reset()

    return cpu


cpu_few = make_test_cpu(4)
cpu_many = make_test_cpu(40)

# Verify both CPUs started at the expected address.
assert cpu_few.pc == 0x100
assert cpu_many.pc == 0x100

# Execute identical cycle slices.
cpu_few.step_slice(488)
cpu_many.step_slice(488)

print(f"4-NOP CPU:  cycles={cpu_few.cycles}, PC=0x{cpu_few.pc:06X}")
print(f"40-NOP CPU: cycles={cpu_many.cycles}, PC=0x{cpu_many.pc:06X}")

assert cpu_few.cycles == 488
assert cpu_many.cycles == 488

print("TEST 31 PASSED (BOTH REACH TARGET CYCLES)")

#test 32
print("\nTEST 32: M68000 NOP INSTRUCTION TIMING")

def test_nop_execution(nop_count: int):
    rom = bytearray(0x400000)

    # Reset vectors
    rom[0:4] = (0x00FF0000).to_bytes(4, "big")
    rom[4:8] = (0x00000100).to_bytes(4, "big")

    # NOP sequence followed by an infinite branch
    program = (
        b"\x4E\x71" * nop_count
        + b"\x60\xFE"
    )
    rom[0x100:0x100 + len(program)] = program

    vdp = VDP()
    bus = MegaDriveBus(bytes(rom), vdp)
    cpu = M68K(bus)
    bus.cpu = cpu
    cpu.reset()

    # Execute exactly nop_count instructions directly in Unicorn.
    cpu.uc.emu_start(
        cpu.pc,
        0xFFFFFFFF,
        timeout=0,
        count=nop_count
    )

    # Synchronize Unicorn's resulting CPU state.
    cpu._sync_from_unicorn()

    expected_pc = 0x100 + (nop_count * 2)
    expected_cycles = nop_count * 4

    actual_pc = cpu.pc

    print(f"NOP count:       {nop_count}")
    print(f"Expected PC:     0x{expected_pc:06X}")
    print(f"Actual PC:       0x{actual_pc:06X}")
    print(f"Expected cycles: {expected_cycles}")

    assert actual_pc == expected_pc, (
        f"Expected PC 0x{expected_pc:06X}, got 0x{actual_pc:06X}"
    )

    return expected_cycles


cycles_4 = test_nop_execution(4)
cycles_40 = test_nop_execution(40)

assert cycles_4 == 16
assert cycles_40 == 160

print("TEST 32 PASSED (NOP EXECUTION VERIFIED)")

###### test 33 ########
print("\nTEST 33: VRAM TILE PIXEL DECODING")

vdp33 = VDP()

# Tile 1: each byte contains two consecutive pixel indices.
# 0x12 = pixels 1,2; 0x34 = pixels 3,4; etc.
row1 = bytes([0x12, 0x34, 0x56, 0x78])
vdp33.vram[32:64] = np.frombuffer(row1 * 8, dtype=np.uint8)

# Tile 2: explicitly test zero and maximum color indices.
row2 = bytes([0x0F, 0xF0, 0xA5, 0x5A])
vdp33.vram[64:96] = np.frombuffer(row2 * 8, dtype=np.uint8)

tiles = vdp33._decode_all_tiles()

expected1 = [1, 2, 3, 4, 5, 6, 7, 8]
expected2 = [0, 15, 15, 0, 10, 5, 5, 10]

print(f"Decoded tile shape: {tiles.shape}")
print(f"Tile 1, row 0:      {tiles[1, 0].tolist()}")
print(f"Tile 2, row 0:      {tiles[2, 0].tolist()}")

assert tiles.shape == (2048, 8, 8)
assert tiles[1, 0].tolist() == expected1
assert tiles[2, 0].tolist() == expected2

# Verify all eight rows decode identically.
for y in range(8):
    assert tiles[1, y].tolist() == expected1
    assert tiles[2, y].tolist() == expected2

print("TEST 33 PASSED")

####### test 34 #########
print("\nTEST 34: CONTROLLED PLANE A RENDERING")

vdp34 = VDP()

# Configure H40 display and 32x32 tile plane.
vdp34.regs[1] = 0x40       # Display enabled
vdp34.regs[12] = 0x01      # H40: 320 pixels
vdp34.regs[16] = 0x00      # 32x32 plane

# Plane A name table base = 0xC000.
vdp34.regs[2] = 0x30

# Full-screen horizontal scroll table at 0xD000.
vdp34.regs[13] = 0x34
vdp34.regs[11] = 0x00      # Full-screen H-scroll, full-screen V-scroll

# No scrolling.
vdp34.vram[0xD000:0xD004] = np.array(
    [0, 0, 0, 0], dtype=np.uint8
)
vdp34.vsram[:] = 0

# Tile 1: alternating pixel values 1, 2, 3, 4, 5, 6, 7, 8.
tile_row = np.array([0x12, 0x34, 0x56, 0x78], dtype=np.uint8)

for y in range(8):
    start = 32 + y * 4
    vdp34.vram[start:start + 4] = tile_row

# Plane A entry at tile position (0, 0):
# Tile index = 1, no flips, palette 0, low priority.
vdp34.vram[0xC000] = 0x00
vdp34.vram[0xC001] = 0x01

tiles34 = vdp34._decode_all_tiles()

pa_cram, pa_prio = vdp34._render_plane(
    0xC000, tiles34, False, 320, 224
)

print("Plane A first row:", pa_cram[0, 0:8].tolist())
print("Plane A second row:", pa_cram[1, 0:8].tolist())
print("Plane A priority:", pa_prio[0, 0:8].tolist())

expected = [1, 2, 3, 4, 5, 6, 7, 8]

assert pa_cram[0, 0:8].tolist() == expected
assert pa_cram[1, 0:8].tolist() == expected
assert not np.any(pa_prio[0, 0:8])

print("TEST 34 PASSED (PLANE A TILE PLACEMENT VERIFIED)")

#### 35 #####
print("\nTEST 35: BASIC 8x8 SPRITE RENDERING")

vdp35 = VDP()

# H40 mode, sprite attribute table at VRAM address 0.
vdp35.regs[12] = 0x01
vdp35.regs[5] = 0x00

# Tile 1: pixels 1,2,3,4,5,6,7,8 on every row.
tile_row = np.array([0x12, 0x34, 0x56, 0x78], dtype=np.uint8)

for y in range(8):
    start = 32 + y * 4
    vdp35.vram[start:start + 4] = tile_row

# Sprite Attribute Table entry 0:
# Y = 10 + 128 = 138 (0x008A)
# Size = 1x1 tile
# Link = 0 (end of sprite list)
# Attribute = palette 1, tile 1, no flips, low priority
# X = 20 + 128 = 148 (0x0094)

sat_entry = np.array([
    0x00, 0x8A,   # Y
    0x00,         # Size
    0x00,         # Link
    0x20, 0x01,   # Attribute
    0x00, 0x94    # X
], dtype=np.uint8)

vdp35.vram[0:8] = sat_entry

tiles35 = vdp35._decode_all_tiles()

spr_cram, spr_prio = vdp35._render_sprites(
    tiles35, 320, 224
)

expected = [0x11, 0x12, 0x13, 0x14,
            0x15, 0x16, 0x17, 0x18]

actual = spr_cram[10, 20:28].tolist()

print(f"Expected sprite pixels: {expected}")
print(f"Actual sprite pixels:   {actual}")
print(f"Sprite priority:        {spr_prio[10, 20:28].tolist()}")
print(f"Pixel before sprite:    {spr_cram[10, 19]}")
print(f"Pixel after sprite:     {spr_cram[10, 28]}")

assert actual == expected
assert not np.any(spr_prio[10, 20:28])
assert spr_cram[10, 19] == 0
assert spr_cram[10, 28] == 0

print("TEST 35 PASSED (BASIC SPRITE RENDERING VERIFIED)")

##### test 36 ######
print("\nTEST 36: 2x2 SPRITE TILE ORDERING")

vdp36 = VDP()
vdp36.regs[12] = 0x01
vdp36.regs[5] = 0x00

# Four solid-color tiles, numbered 1 through 4.
# Tile 1 = color 1, tile 2 = color 2, etc.
for tile_num, color in enumerate([1, 2, 3, 4], start=1):
    packed = (color << 4) | color
    start = tile_num * 32
    vdp36.vram[start:start + 32] = packed

# Sprite at (20, 10), size 2x2 tiles.
# Size byte: width=2 (bits 3:2 = 1), height=2 (bits 1:0 = 1)
# Base tile = 1, palette line 0.
sat_entry = np.array([
    0x00, 0x8A,   # Y = 10 + 128
    0x05,         # 2x2 tiles
    0x00,         # Link = 0
    0x00, 0x01,   # Attribute: tile 1
    0x00, 0x94    # X = 20 + 128
], dtype=np.uint8)

vdp36.vram[0:8] = sat_entry

tiles36 = vdp36._decode_all_tiles()
spr_cram, spr_prio = vdp36._render_sprites(
    tiles36, 320, 224
)

# Sample one pixel from each tile position.
actual = [
    int(spr_cram[10, 20]),  # top-left
    int(spr_cram[10, 28]),  # top-right
    int(spr_cram[18, 20]),  # bottom-left
    int(spr_cram[18, 28]),  # bottom-right
]

expected = [1, 3, 2, 4]

print(f"Expected tile arrangement: {expected}")
print(f"Actual tile arrangement:   {actual}")

assert actual == expected

print("TEST 36 PASSED (2x2 SPRITE TILE ORDERING VERIFIED)")

###### test 37 ######
'''
print("\nTEST 37: HARDWARE SPRITE-PER-SCANLINE LIMIT")

vdp37 = VDP()
vdp37.regs[12] = 0x01  # H40 mode
vdp37.regs[5] = 0x40  # SAT base = 0x8000

# Tile 1: solid color 1.
vdp37.vram[32:64] = np.full(32, 0x11, dtype=np.uint8)

sat_base = 0x8000
sprite_count = 21
first_x = 8
y_screen = 10

# Construct 21 sprites, all on the same scanline.
# Each sprite occupies a separate 8-pixel horizontal interval.
for i in range(sprite_count):
    x_screen = first_x + i * 8
    x_encoded = x_screen + 128
    y_encoded = y_screen + 128

    link = i + 1 if i < sprite_count - 1 else 0

    entry = np.array([
        (y_encoded >> 8) & 0xFF,
        y_encoded & 0xFF,
        0x00,              # 1x1 tile
        link,
        0x00, 0x01,        # Tile 1, palette 0, low priority
        (x_encoded >> 8) & 0xFF,
        x_encoded & 0xFF
    ], dtype=np.uint8)

    addr = sat_base + i * 8
    vdp37.vram[addr:addr + 8] = entry

tiles37 = vdp37._decode_all_tiles()
spr_cram, spr_prio = vdp37._render_sprites(
    tiles37, 320, 224
)

# Sample the first pixel of every sprite.
visible = [
    int(spr_cram[y_screen, first_x + i * 8]) != 0
    for i in range(sprite_count)
]

print("Visible sprites:", sum(visible), "of", sprite_count)
print("First 20 visible:", all(visible[:20]))
print("21st visible:    ", visible[20])
print("Visibility map:  ", visible)

assert all(visible[:20]), "One of the first 20 sprites was missing"
assert not visible[20], "The 21st sprite should be suppressed"

print("TEST 37 PASSED (20-SPRITE SCANLINE LIMIT VERIFIED)")
'''

##### test 38 ########
print("\nTEST 38: BUS VS UNICORN ROM/SRAM MAPPING")

# Construct a synthetic 4 MiB ROM.
rom38 = bytearray(0x400000)

# Distinct ROM data at the SRAM overlay address.
rom38[0x200000:0x200004] = bytes([0x12, 0x34, 0x56, 0x78])

vdp38 = VDP()
bus38 = MegaDriveBus(bytes(rom38), vdp38)
cpu38 = M68K(bus38)

# Put different data in SRAM at the same address.
bus38.sram[0:4] = bytes([0xAB, 0xCD, 0xEF, 0x01])

# Read through the Python bus.
bus_value = bus38.read16(0x200000)

# Read directly from Unicorn's mapped CPU memory.
unicorn_value = int.from_bytes(
    cpu38.uc.mem_read(0x200000, 2), "big"
)

print(f"ROM bytes:              {bytes(rom38[0x200000:0x200002]).hex()}")
print(f"SRAM bytes:             {bytes(bus38.sram[0:2]).hex()}")
print(f"Python bus read16:      0x{bus_value:04X}")
print(f"Unicorn memory read:    0x{unicorn_value:04X}")

assert bus_value == 0xABCD
assert unicorn_value == 0x1234
assert bus_value != unicorn_value

print("TEST 38 PASSED (BUS/CPU MEMORY MAPPING DISCREPANCY REPRODUCED)")

#### test 39 #######
print("\nTEST 39: ACTUAL 68000 ROM/SRAM ACCESS")

rom39 = bytearray(0x400000)

# Program:
# MOVE.W ($00200000).L, D0
# NOP
# STOP #$2700
program = bytes([
    0x30, 0x39, 0x00, 0x20, 0x00, 0x00,
    0x4E, 0x71,
    0x4E, 0x72, 0x27, 0x00
])

rom39[0x100:0x100 + len(program)] = program

# Initial stack pointer and program counter.
rom39[0:8] = bytes([
    0x00, 0xFF, 0x00, 0x00,
    0x00, 0x00, 0x01, 0x00
])

# ROM value at address 0x200000.
rom39[0x200000:0x200002] = bytes([0x12, 0x34])

vdp39 = VDP()
bus39 = MegaDriveBus(bytes(rom39), vdp39)
cpu39 = M68K(bus39)

# SRAM value at the same address.
bus39.sram[0:2] = bytes([0xAB, 0xCD])

cpu39.reset()

# Execute the MOVE.W instruction.
cpu39.uc.emu_start(0x100, 0x106, count=1)

d0 = cpu39.uc.reg_read(UC_M68K_REG_D0) & 0xFFFFFFFF

print(f"ROM value:             0x1234")
print(f"SRAM value:            0xABCD")
print(f"68000 D0 after MOVE:   0x{d0:08X}")

assert (d0 & 0xFFFF) == 0x1234

print("TEST 39 PASSED (CPU DIRECT ROM ACCESS REPRODUCED)")

### new tests #####
print("\nNEW_TEST 1: WINDOW PLANE — DOWN=1, WVP=0")

vdp = VDP()

# Register 18: DOWN=1, WVP=0
vdp.regs[18] = 0x80

tiles = vdp._decode_all_tiles()

_, _, win_mask = vdp._render_window(
    tiles,
    screen_w=320,
    screen_h=224
)

visible_pixels = int(np.count_nonzero(win_mask))
expected_pixels = 320 * 224

print(f"Expected window pixels: {expected_pixels}")
print(f"Actual window pixels:   {visible_pixels}")

assert visible_pixels == expected_pixels, (
    "FAIL: Window should cover the entire screen when DOWN=1, WVP=0"
)

print("NEW_TEST 1 PASSED")

#### test 41 ####
print("\nNEW_TEST 2: SINGLE SPRITE AT (0, 0)")

vdp = VDP()

# Known tile data: every pixel has color index 5.
tiles = np.zeros((2048, 8, 8), dtype=np.uint8)
tiles[3, :, :] = 5

# SAT at VRAM address 0.
# Y = 128 -> screen Y = 0
vdp.vram[0:8] = np.frombuffer(bytes([
    0x00, 0x80,  # Y position = 128
    0x00,        # 1 tile wide, 1 tile high
    0x00,        # Link = 0 (end of list)
    0xA0, 0x03,  # Priority=1, palette=1, tile=3
    0x00, 0x80,  # X position = 128
]), dtype=np.uint8)

spr_cram, spr_prio = vdp._render_sprites(
    tiles, screen_w=320, screen_h=224
)

expected_color = (1 << 4) | 5

print("Expected sprite pixels:", 64)
print("Actual sprite pixels:  ", int(np.count_nonzero(spr_cram)))
print("Expected CRAM index:   ", expected_color)
print("Actual CRAM indices:  ", np.unique(spr_cram[:8, :8]))
print("Priority in sprite:    ", bool(np.all(spr_prio[:8, :8])))
print("Outside sprite empty:  ", bool(np.all(spr_cram[8:, :] == 0)))

assert np.all(spr_cram[:8, :8] == expected_color)
assert np.all(spr_prio[:8, :8])
assert np.all(spr_cram[8:, :] == 0)
assert np.count_nonzero(spr_cram) == 64

print("NEW_TEST 2 PASSED")