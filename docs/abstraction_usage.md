 1. Reading VDP Control Port commands (zero 0xE000 / 0x3FFF masks!):
cmd = VDPCommandWord(self.command_latch)
self.ram_target = cmd.target_code     # e.g., VRAM_WRITE, CRAM_WRITE, VSRAM_WRITE
self.addr_reg   = cmd.address         # Clean 16-bit target address

# 2. Rendering Sprites (all 80 sprites processed at once!):
sprites = SpriteAttributeTable(self.vram, base_addr=self.sprite_table_addr)
visible_mask = (sprites.y > -32) & (sprites.y < 224)
active_tiles = sprites.attrs.tile_idx[visible_mask]
active_pals  = sprites.attrs.pal_line[visible_mask]

# 3. Looking up RGB colors from CRAM (zero BGR bit-shifting!):
palette_rgb = self.cram_view.rgb888   # Shape: (4, 16, 3)
pixel_color = palette_rgb[pal_line, color_idx]

===========================================================================================
# 1. Control Port register writes:
self.regs.write(reg_cmd.reg_num, reg_cmd.reg_value)

# 2. Rendering planes (zero address shifting or plane-size lookup tables!):
if self.regs.display_enable:
    plane_a = VDPPlane(
        self.vram,
        base_addr=self.regs.plane_a_addr,
        width=self.regs.plane_width_tiles,
        height=self.regs.plane_height_tiles,
    )

# 3. DMA execution (automatically fixes the Reg 23 0x3F / 23-bit overlap bug!):
if self.regs.dma_enable and self.regs.dma_mode == 2:
    self.run_dma_fill(length=self.regs.dma_length, step=self.regs.auto_increment)
===============================================================================================
# Initialize views directly from VDP registers (Zero hex masks or mode math!)
hscroll = HScrollTable(
    self.vram.buf,
    base_addr=self.regs.hscroll_addr,
    mode=self.regs.hscroll_mode,
    screen_height=self.regs.screen_height,
)

vscroll = VScrollTable(
    self.vsram.buf,
    mode=self.regs.vscroll_mode,
    screen_width=self.regs.screen_width,
)

# --- Inside your vectorized plane renderer ---
# Plane A effective source coordinates for every pixel (y, x) on screen:
# Note: Genesis HScroll moves the plane RIGHT (so we subtract hscroll),
#       and VScroll moves the plane UP (so we add vscroll).
y_grid, x_grid = np.ogrid[:self.regs.screen_height, :self.regs.screen_width]

src_x_a = (x_grid - hscroll.plane_a[:, None]) % (self.regs.plane_width_tiles * 8)
src_y_a = (y_grid + vscroll.plane_a[None, :]) % (self.regs.plane_height_tiles * 8)
====================================================================================================