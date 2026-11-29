/*
 * SPDX-FileCopyrightText: 2026 InZane
 * SPDX-License-Identifier: GPL-2.0-only
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; version 2 of the License.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program; if not, write to the Free Software Foundation, Inc.,
 * 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
 */

#include <stdint.h>

void render_scanline_c(
    int y,
    int w,
    const uint8_t *vram,
    const uint8_t *vsram,
    const uint8_t *regs,
    const uint8_t *palette_flat,
    uint8_t *out_row
) {
    if ((regs[1] & 0x40) == 0) {
        int bg = regs[7] & 0x3F;
        uint8_t r = palette_flat[bg * 3 + 0];
        uint8_t g = palette_flat[bg * 3 + 1];
        uint8_t b = palette_flat[bg * 3 + 2];
        for (int x = 0; x < w; x++) {
            out_row[x * 3 + 0] = r;
            out_row[x * 3 + 1] = g;
            out_row[x * 3 + 2] = b;
        }
        return;
    }

    int h40 = (regs[12] & 0x01) != 0;
    static const int size_lut[4] = {32, 64, 32, 128};
    int r16 = regs[16];
    int pw = size_lut[r16 & 0x03];
    int ph = size_lut[(r16 >> 4) & 0x03];
    int pw_mask = (pw << 3) - 1;
    int ph_mask = (ph << 3) - 1;

    int plane_a_base = (regs[2] & 0x38) << 10;
    int plane_b_base = (regs[4] & 0x07) << 13;
    int win_base = (regs[3] & (h40 ? 0x3C : 0x3E)) << 10;
    int win_w = h40 ? 64 : 32;
    int spr_base = (regs[5] & (h40 ? 0x7E : 0x7F)) << 9;

    int h_mode = regs[11] & 0x03;
    int h_line = (h_mode == 0) ? 0 : ((h_mode == 2) ? (y & ~7) : y);
    int h_addr = (((regs[13] & 0x3F) << 10) + (h_line << 2)) & 0xFFFC;
    int h_off_a = ((vram[h_addr] << 8) | vram[h_addr + 1]) & 0x03FF;
    int h_off_b = ((vram[h_addr + 2] << 8) | vram[h_addr + 3]) & 0x03FF;

    int v_col_mode = (regs[11] & 0x04) != 0;

    int r17 = regs[17];
    int r18 = regs[18];
    int v_edge = (r18 & 0x1F) * 8;
    int win_full_v = (r18 & 0x80) ? (y >= v_edge) : (y < v_edge);
    int h_edge = (r17 & 0x1F) * 16;
    int win_right = (r17 & 0x80) != 0;

    int max_spr = h40 ? 80 : 64;
    int max_line_spr = h40 ? 20 : 16;
    int max_spr_px = h40 ? 320 : 256;
    int spr_idx_buf[20];
    int spr_count = 0;
    int spr_px_total = 0;
    int idx = 0;
    uint8_t visited[80] = {0};

    while (idx < max_spr && !visited[idx]) {
        visited[idx] = 1;
        int sa = (spr_base + idx * 8) & 0xFFF8;
        int sy = (((vram[sa] << 8) | vram[sa + 1]) & 0x01FF) - 128;
        int sh = ((vram[sa + 2] & 0x03) + 1) << 3;
        if (sy <= y && y < sy + sh) {
            int sw = (((vram[sa + 2] >> 2) & 0x03) + 1) << 3;
            spr_idx_buf[spr_count++] = idx;
            spr_px_total += sw;
            if (spr_count >= max_line_spr || spr_px_total >= max_spr_px) break;
        }
        int nxt = vram[sa + 3] & 0x7F;
        if (nxt == 0) break;
        idx = nxt;
    }

    int bg_idx = regs[7] & 0x3F;

    for (int x = 0; x < w; x++) {
        int vs_off = v_col_mode ? ((x >> 4) * 4) : 0;
        if (vs_off >= 0x50) vs_off %= 0x50;
        int v_off_a = ((vsram[vs_off] << 8) | vsram[vs_off + 1]) & 0x07FF;
        int v_off_b = ((vsram[vs_off + 2] << 8) | vsram[vs_off + 3]) & 0x07FF;

        // 1. Plane B
        int bx = (x - h_off_b) & pw_mask;
        int by = (y + v_off_b) & ph_mask;
        int b_nt = (plane_b_base + (((by >> 3) * pw + (bx >> 3)) << 1)) & 0xFFFE;
        int b_ent = (vram[b_nt] << 8) | vram[b_nt + 1];
        int b_px = (b_ent & 0x0800) ? (7 - (bx & 7)) : (bx & 7);
        int b_py = (b_ent & 0x1000) ? (7 - (by & 7)) : (by & 7);
        uint8_t b_byte = vram[(((b_ent & 0x07FF) << 5) + (b_py << 2) + (b_px >> 1)) & 0xFFFF];
        int b_nib = (b_px & 1) ? (b_byte & 0x0F) : (b_byte >> 4);
        int b_col = b_nib ? ((((b_ent >> 13) & 0x03) << 4) | b_nib) : 0;
        int b_pri = (b_ent & 0x8000) != 0;

        // 2. Plane A or Window
        int in_win = win_full_v || (win_right ? (x >= h_edge) : (x < h_edge));
        int a_ent, a_px, a_py;
        if (in_win) {
            int a_nt = (win_base + (((y >> 3) * win_w + (x >> 3)) << 1)) & 0xFFFE;
            a_ent = (vram[a_nt] << 8) | vram[a_nt + 1];
            a_px = (a_ent & 0x0800) ? (7 - (x & 7)) : (x & 7);
            a_py = (a_ent & 0x1000) ? (7 - (y & 7)) : (y & 7);
        } else {
            int ax = (x - h_off_a) & pw_mask;
            int ay = (y + v_off_a) & ph_mask;
            int a_nt = (plane_a_base + (((ay >> 3) * pw + (ax >> 3)) << 1)) & 0xFFFE;
            a_ent = (vram[a_nt] << 8) | vram[a_nt + 1];
            a_px = (a_ent & 0x0800) ? (7 - (ax & 7)) : (ax & 7);
            a_py = (a_ent & 0x1000) ? (7 - (ay & 7)) : (ay & 7);
        }
        uint8_t a_byte = vram[(((a_ent & 0x07FF) << 5) + (a_py << 2) + (a_px >> 1)) & 0xFFFF];
        int a_nib = (a_px & 1) ? (a_byte & 0x0F) : (a_byte >> 4);
        int a_col = a_nib ? ((((a_ent >> 13) & 0x03) << 4) | a_nib) : 0;
        int a_pri = (a_ent & 0x8000) != 0;

        // 3. Sprites
        int s_col = 0;
        int s_pri = 0;
        for (int si = 0; si < spr_count; si++) {
            int sa = (spr_base + spr_idx_buf[si] * 8) & 0xFFF8;
            int sx = (((vram[sa + 6] << 8) | vram[sa + 7]) & 0x01FF) - 128;
            int wt = ((vram[sa + 2] >> 2) & 0x03) + 1;
            int sw = wt << 3;
            if (sx <= x && x < sx + sw) {
                int sy = (((vram[sa] << 8) | vram[sa + 1]) & 0x01FF) - 128;
                int ht = (vram[sa + 2] & 0x03) + 1;
                int sh = ht << 3;
                int attr = (vram[sa + 4] << 8) | vram[sa + 5];
                int lx = (attr & 0x0800) ? (sw - 1 - (x - sx)) : (x - sx);
                int ly = (attr & 0x1000) ? (sh - 1 - (y - sy)) : (y - sy);
                int tid = ((attr & 0x07FF) + (lx >> 3) * ht + (ly >> 3)) & 0x07FF;
                uint8_t s_byte = vram[((tid << 5) + ((ly & 7) << 2) + ((lx & 7) >> 1)) & 0xFFFF];
                int s_nib = (lx & 1) ? (s_byte & 0x0F) : (s_byte >> 4);
                if (s_nib != 0) {
                    s_col = (((attr >> 13) & 0x03) << 4) | s_nib;
                    s_pri = (attr & 0x8000) != 0;
                    break;
                }
            }
        }

        // 4. Priority Compositing
        int final_idx = bg_idx;
        if (b_col && !b_pri) final_idx = b_col;
        if (a_col && !a_pri) final_idx = a_col;
        if (s_col && !s_pri) final_idx = s_col;
        if (b_col && b_pri) final_idx = b_col;
        if (a_col && a_pri) final_idx = a_col;
        if (s_col && s_pri) final_idx = s_col;

        out_row[x * 3 + 0] = palette_flat[final_idx * 3 + 0];
        out_row[x * 3 + 1] = palette_flat[final_idx * 3 + 1];
        out_row[x * 3 + 2] = palette_flat[final_idx * 3 + 2];
    }
}
