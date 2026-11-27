#uv run python - <<'PY'
from vyperdrive.vdp import VDP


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

print("\nALL TESTS PASSED")