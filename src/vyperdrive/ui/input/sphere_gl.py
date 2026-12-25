# SPDX-License-Identifier: MIT
from __future__ import annotations

import ctypes
import math
import sys
from collections import OrderedDict

import cv2
import numpy as np
import sdl2

GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100
GL_TEXTURE_2D = 0x0DE1
GL_TEXTURE0 = 0x84C0
GL_RGBA8 = 0x8058
GL_RGBA = 0x1908
GL_UNSIGNED_BYTE = 0x1401
GL_DEPTH_COMPONENT24 = 0x81A6
GL_RENDERBUFFER = 0x8D41
GL_FRAMEBUFFER = 0x8D40
GL_DRAW_FRAMEBUFFER = 0x8CA9
GL_READ_FRAMEBUFFER = 0x8CA8
GL_COLOR_ATTACHMENT0 = 0x8CE0
GL_DEPTH_ATTACHMENT = 0x8D00
GL_FRAMEBUFFER_COMPLETE = 0x8CD5
GL_DRAW_FRAMEBUFFER_BINDING = 0x8CA6
GL_READ_FRAMEBUFFER_BINDING = 0x8CAA
GL_RENDERBUFFER_BINDING = 0x8CA7
GL_PIXEL_UNPACK_BUFFER = 0x88EC
GL_PIXEL_UNPACK_BUFFER_BINDING = 0x88EF
GL_UNPACK_SWAP_BYTES = 0x0CF0
GL_UNPACK_ROW_LENGTH = 0x0CF2
GL_UNPACK_SKIP_ROWS = 0x0CF3
GL_UNPACK_SKIP_PIXELS = 0x0CF4
GL_UNPACK_ALIGNMENT = 0x0CF5
GL_MAX_SAMPLES = 0x8D57
GL_MULTISAMPLE = 0x809D
GL_LINEAR_MIPMAP_LINEAR = 0x2703
GL_NEAREST = 0x2600
GL_ARRAY_BUFFER = 0x8892
GL_STATIC_DRAW = 0x88E4
GL_FLOAT = 0x1406
GL_TRIANGLES = 0x0004
GL_DEPTH_TEST = 0x0B71
GL_DEPTH_WRITEMASK = 0x0B72
GL_DEPTH_FUNC = 0x0B74
GL_LESS = 0x0201
GL_LEQUAL = 0x0203
GL_CULL_FACE = 0x0B44
GL_BLEND = 0x0BE2
GL_SCISSOR_TEST = 0x0C11
GL_SRC_ALPHA = 0x0302
GL_ONE_MINUS_SRC_ALPHA = 0x0303
GL_ONE = 1
GL_LINEAR = 0x2601
GL_CLAMP_TO_EDGE = 0x812F
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_VERTEX_SHADER = 0x8B31
GL_FRAGMENT_SHADER = 0x8B30
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82
GL_VIEWPORT = 0x0BA2
GL_CURRENT_PROGRAM = 0x8B8D
GL_VERTEX_ARRAY_BINDING = 0x85B5
GL_ARRAY_BUFFER_BINDING = 0x8894
GL_ACTIVE_TEXTURE = 0x84E0
GL_TEXTURE_BINDING_2D = 0x8069
GL_BLEND_SRC_RGB = 0x80C9
GL_BLEND_DST_RGB = 0x80C8
GL_BLEND_SRC_ALPHA = 0x80CB
GL_BLEND_DST_ALPHA = 0x80CA
GL_COLOR_CLEAR_VALUE = 0x0C22

_VS = b"""#version 330 compatibility
layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec3 a_norm;
layout(location = 2) in vec2 a_uv;
layout(location = 3) in vec4 a_col;
uniform float u_scale;
uniform mat3 u_rot;
uniform int u_mode;
out vec3 v_norm;
out vec2 v_uv;
out vec4 v_col;
void main() {
    vec3 p = u_rot * a_pos;
    if (u_mode == 1) {
        vec3 d = u_rot * a_norm;
        float ln = max(length(d.xy), 1e-5);
        p.xy += vec2(-d.y / ln, d.x / ln) * a_uv.x;
    }
    gl_Position = vec4(p.x * u_scale, -p.y * u_scale, -p.z * 0.85, 1.0);
    v_norm = u_rot * a_norm;
    v_uv = a_uv;
    v_col = a_col;
}
"""

_FS = b"""#version 330 compatibility
uniform int u_mode;
uniform sampler2D u_tex;
in vec3 v_norm;
in vec2 v_uv;
in vec4 v_col;
out vec4 frag_col;
void main() {
    if (u_mode == 2) {
        vec4 t = texture(u_tex, v_uv);
        float a = t.a * v_col.a;
        if (a < 0.04) discard;
        frag_col = vec4(t.rgb * v_col.rgb, a);
        return;
    }
    if (u_mode == 1) {
        frag_col = v_col;
        return;
    }
    vec3 n = normalize(v_norm);
    if (n.z < 0.0) n = -n;
    vec3 l = normalize(vec3(-0.42, -0.52, 0.74));
    float diff = max(dot(n, l), 0.0);
    float rim = pow(1.0 - max(n.z, 0.0), 2.5) * 0.22;
    vec3 col = v_col.rgb * (0.58 + 0.56 * diff) + v_col.rgb * rim;
    frag_col = vec4(clamp(col, 0.0, 1.0), v_col.a);
}
"""

_NDC_SCALE = 0.88


def _rot_mat(yaw: float, pitch: float) -> np.ndarray:
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float32)
    rx = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]], dtype=np.float32)
    return np.ascontiguousarray(rx @ ry, dtype=np.float32)


def _sph(r: float, lon: float, lat: float) -> tuple[float, float, float]:
    cl, sl = math.cos(lat), math.sin(lat)
    return (r * cl * math.sin(lon), r * sl, r * cl * math.cos(lon))


def _push_tri(out: list[float], p0, p1, p2, n0, n1, n2, uv0, uv1, uv2, col) -> None:
    r, g, b, a = col
    out.extend((*p0, *n0, *uv0, r, g, b, a, *p1, *n1, *uv1, r, g, b, a, *p2, *n2, *uv2, r, g, b, a))


def _push_quad(out: list[float], p0, p1, p2, p3, n0, n1, n2, n3, uv0, uv1, uv2, uv3, col) -> None:
    _push_tri(out, p0, p1, p2, n0, n1, n2, uv0, uv1, uv2, col)
    _push_tri(out, p0, p2, p3, n0, n2, n3, uv0, uv2, uv3, col)


def _push_ribbon(out: list[float], a, b, width: float, col) -> None:
    dx, dy, dz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    if dx * dx + dy * dy + dz * dz < 1e-10:
        return
    hw = 0.5 * width
    d = (dx, dy, dz)
    _push_quad(out, a, b, b, a, d, d, d, d, (-hw, 0.0), (-hw, 0.0), (hw, 0.0), (hw, 0.0), col)


def _push_polyline_ribbon(out: list[float], pts: list[tuple[float, float, float]], width: float, col) -> None:
    for i in range(len(pts) - 1):
        _push_ribbon(out, pts[i], pts[i + 1], width, col)


def _render_label_rgba(label: str, is_sel: bool, col_rgb: tuple[float, float, float]) -> np.ndarray:
    w, h = 512, 96
    img = np.zeros((h, w, 4), dtype=np.uint8)
    font = cv2.FONT_HERSHEY_DUPLEX
    scale = 1.65 if is_sel else 1.38
    thick = 3 if is_sel else 2
    (tw, th), _ = cv2.getTextSize(label, font, scale, thick)
    max_w = w - 40
    if tw > max_w and tw > 0:
        scale *= max_w / float(tw)
        thick = max(1, int(round(thick * scale / 1.4)))
        (tw, th), _ = cv2.getTextSize(label, font, scale, thick)
    x = max(8, (w - tw) // 2)
    y = (h + th) // 2 - 2
    r = int(max(0, min(255, round(col_rgb[0] * 255.0))))
    g = int(max(0, min(255, round(col_rgb[1] * 255.0))))
    b = int(max(0, min(255, round(col_rgb[2] * 255.0))))
    cv2.putText(img, label, (x + 2, y + 2), font, scale, (0, 0, 0, 210), thick + 2, cv2.LINE_AA)
    cv2.putText(img, label, (x, y), font, scale, (r, g, b, 255), thick, cv2.LINE_AA)
    return img


class SphereGLRenderer:
    """Zero-copy OpenGL 3.3 z-buffered carved-sphere renderer backed by an SDL_Texture."""

    def __init__(self) -> None:
        self._ready = False
        self._failed = False
        self._fbo = 0
        self._depth_rb = 0
        self._msaa_fbo = 0
        self._msaa_color_rb = 0
        self._msaa_depth_rb = 0
        self._msaa_samples = 0
        self._sdl_tex = None
        self._sdl_tid = 0
        self._gl_color_tex = 0
        self._fbo_size = 0
        self._prog = 0
        self._vao = 0
        self._vbo_lit = 0
        self._vbo_unlit = 0
        self._cnt_lit = 0
        self._cnt_unlit = 0
        self._label_vbos: list[tuple[int, int, int]] = []  # (vbo, count, gl_tex)
        self._mesh_key = None
        self._u_scale = -1
        self._u_rot = -1
        self._u_mode = -1
        self._u_tex = -1
        self._label_cache: OrderedDict[tuple[str, bool, int, int, int], int] = OrderedDict()

    def _proc(self, name: bytes, restype, *argtypes):
        addr = sdl2.SDL_GL_GetProcAddress(name)
        if not addr:
            raise RuntimeError(f"Missing OpenGL proc: {name.decode()}")
        return ctypes.CFUNCTYPE(restype, *argtypes)(addr)

    def _init_gl(self) -> bool:
        if self._ready:
            return True
        if self._failed:
            return False
        try:
            vp = ctypes.c_void_p
            ui, ii, ff, ub = ctypes.c_uint, ctypes.c_int, ctypes.c_float, ctypes.c_ubyte
            p_ui, p_ii, p_ff, p_ub = ctypes.POINTER(ui), ctypes.POINTER(ii), ctypes.POINTER(ff), ctypes.POINTER(ub)

            self.glGenFramebuffers = self._proc(b"glGenFramebuffers", None, ii, p_ui)
            self.glDeleteFramebuffers = self._proc(b"glDeleteFramebuffers", None, ii, p_ui)
            self.glBindFramebuffer = self._proc(b"glBindFramebuffer", None, ui, ui)
            self.glFramebufferTexture2D = self._proc(b"glFramebufferTexture2D", None, ui, ui, ui, ui, ii)
            self.glFramebufferRenderbuffer = self._proc(b"glFramebufferRenderbuffer", None, ui, ui, ui, ui)
            self.glCheckFramebufferStatus = self._proc(b"glCheckFramebufferStatus", ui, ui)
            self.glGenRenderbuffers = self._proc(b"glGenRenderbuffers", None, ii, p_ui)
            self.glDeleteRenderbuffers = self._proc(b"glDeleteRenderbuffers", None, ii, p_ui)
            self.glBindRenderbuffer = self._proc(b"glBindRenderbuffer", None, ui, ui)
            self.glRenderbufferStorage = self._proc(b"glRenderbufferStorage", None, ui, ui, ii, ii)
            self.glGenTextures = self._proc(b"glGenTextures", None, ii, p_ui)
            self.glDeleteTextures = self._proc(b"glDeleteTextures", None, ii, p_ui)
            self.glBindTexture = self._proc(b"glBindTexture", None, ui, ui)
            self.glActiveTexture = self._proc(b"glActiveTexture", None, ui)
            self.glTexImage2D = self._proc(b"glTexImage2D", None, ui, ii, ii, ii, ii, ii, ui, ui, vp)
            self.glTexParameteri = self._proc(b"glTexParameteri", None, ui, ui, ii)
            self.glCreateShader = self._proc(b"glCreateShader", ui, ui)
            self.glShaderSource = self._proc(b"glShaderSource", None, ui, ii, ctypes.POINTER(ctypes.c_char_p), vp)
            self.glCompileShader = self._proc(b"glCompileShader", None, ui)
            self.glGetShaderiv = self._proc(b"glGetShaderiv", None, ui, ui, p_ii)
            self.glGetShaderInfoLog = self._proc(b"glGetShaderInfoLog", None, ui, ii, p_ii, ctypes.c_char_p)
            self.glDeleteShader = self._proc(b"glDeleteShader", None, ui)
            self.glCreateProgram = self._proc(b"glCreateProgram", ui)
            self.glAttachShader = self._proc(b"glAttachShader", None, ui, ui)
            self.glLinkProgram = self._proc(b"glLinkProgram", None, ui)
            self.glGetProgramiv = self._proc(b"glGetProgramiv", None, ui, ui, p_ii)
            self.glGetProgramInfoLog = self._proc(b"glGetProgramInfoLog", None, ui, ii, p_ii, ctypes.c_char_p)
            self.glUseProgram = self._proc(b"glUseProgram", None, ui)
            self.glGetUniformLocation = self._proc(b"glGetUniformLocation", ii, ui, ctypes.c_char_p)
            self.glUniform1f = self._proc(b"glUniform1f", None, ii, ff)
            self.glUniform1i = self._proc(b"glUniform1i", None, ii, ii)
            self.glUniformMatrix3fv = self._proc(b"glUniformMatrix3fv", None, ii, ii, ub, p_ff)
            self.glGenVertexArrays = self._proc(b"glGenVertexArrays", None, ii, p_ui)
            self.glBindVertexArray = self._proc(b"glBindVertexArray", None, ui)
            self.glGenBuffers = self._proc(b"glGenBuffers", None, ii, p_ui)
            self.glDeleteBuffers = self._proc(b"glDeleteBuffers", None, ii, p_ui)
            self.glBindBuffer = self._proc(b"glBindBuffer", None, ui, ui)
            self.glBufferData = self._proc(b"glBufferData", None, ui, ctypes.c_ssize_t, vp, ui)
            self.glEnableVertexAttribArray = self._proc(b"glEnableVertexAttribArray", None, ui)
            self.glVertexAttribPointer = self._proc(b"glVertexAttribPointer", None, ui, ii, ui, ub, ii, vp)
            self.glDrawArrays = self._proc(b"glDrawArrays", None, ui, ii, ii)
            self.glViewport = self._proc(b"glViewport", None, ii, ii, ii, ii)
            self.glClearColor = self._proc(b"glClearColor", None, ff, ff, ff, ff)
            self.glClear = self._proc(b"glClear", None, ui)
            self.glEnable = self._proc(b"glEnable", None, ui)
            self.glDisable = self._proc(b"glDisable", None, ui)
            self.glIsEnabled = self._proc(b"glIsEnabled", ub, ui)
            self.glDepthMask = self._proc(b"glDepthMask", None, ub)
            self.glDepthFunc = self._proc(b"glDepthFunc", None, ui)
            self.glBlendFuncSeparate = self._proc(b"glBlendFuncSeparate", None, ui, ui, ui, ui)
            self.glGetIntegerv = self._proc(b"glGetIntegerv", None, ui, p_ii)
            self.glGetBooleanv = self._proc(b"glGetBooleanv", None, ui, p_ub)
            self.glGetFloatv = self._proc(b"glGetFloatv", None, ui, p_ff)
            self.glPixelStorei = self._proc(b"glPixelStorei", None, ui, ii)
            self.glGenerateMipmap = self._proc(b"glGenerateMipmap", None, ui)
            self.glRenderbufferStorageMultisample = self._proc(b"glRenderbufferStorageMultisample", None, ui, ii, ui, ii, ii)
            self.glBlitFramebuffer = self._proc(b"glBlitFramebuffer", None, ii, ii, ii, ii, ii, ii, ii, ii, ui, ui)

            vs = self._compile(GL_VERTEX_SHADER, _VS)
            fs = self._compile(GL_FRAGMENT_SHADER, _FS)
            prog = self.glCreateProgram()
            self.glAttachShader(prog, vs)
            self.glAttachShader(prog, fs)
            self.glLinkProgram(prog)
            ok = ii(0)
            self.glGetProgramiv(prog, GL_LINK_STATUS, ctypes.byref(ok))
            self.glDeleteShader(vs)
            self.glDeleteShader(fs)
            if not ok.value:
                buf = ctypes.create_string_buffer(1024)
                self.glGetProgramInfoLog(prog, 1024, None, buf)
                raise RuntimeError(f"Shader link failed: {buf.value.decode(errors='replace')}")
            self._prog = int(prog)
            self._u_scale = self.glGetUniformLocation(self._prog, b"u_scale")
            self._u_rot = self.glGetUniformLocation(self._prog, b"u_rot")
            self._u_mode = self.glGetUniformLocation(self._prog, b"u_mode")
            self._u_tex = self.glGetUniformLocation(self._prog, b"u_tex")

            vao = ui(0); self.glGenVertexArrays(1, ctypes.byref(vao)); self._vao = int(vao.value)
            vbo_l = ui(0); self.glGenBuffers(1, ctypes.byref(vbo_l)); self._vbo_lit = int(vbo_l.value)
            vbo_u = ui(0); self.glGenBuffers(1, ctypes.byref(vbo_u)); self._vbo_unlit = int(vbo_u.value)
            self._ready = True
            return True
        except Exception as exc:
            print(f"[SPHERE-GL] Init failed, falling back to 2D ImGui: {exc}", file=sys.stderr)
            self._failed = True
            return False

    def _compile(self, kind: int, src: bytes) -> int:
        sh = self.glCreateShader(kind)
        self.glShaderSource(sh, 1, (ctypes.c_char_p * 1)(src), None)
        self.glCompileShader(sh)
        ok = ctypes.c_int(0)
        self.glGetShaderiv(sh, GL_COMPILE_STATUS, ctypes.byref(ok))
        if not ok.value:
            buf = ctypes.create_string_buffer(1024)
            self.glGetShaderInfoLog(sh, 1024, None, buf)
            raise RuntimeError(f"Shader compile failed: {buf.value.decode(errors='replace')}")
        return int(sh)

    def _ensure_fbo(self, size: int, ui_obj) -> bool:
        size = max(512, min(1024, int(size)))
        still_owned = bool(self._sdl_tex and self._sdl_tid and ui_obj._textures.get(self._sdl_tid) is self._sdl_tex)
        if size == self._fbo_size and self._fbo and self._gl_color_tex and still_owned:
            return True
        ii, ui = ctypes.c_int, ctypes.c_uint
        prev_df = ii(0); self.glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, ctypes.byref(prev_df))
        prev_rf = ii(0); self.glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, ctypes.byref(prev_rf))
        prev_rb = ii(0); self.glGetIntegerv(GL_RENDERBUFFER_BINDING, ctypes.byref(prev_rb))
        prev_act = ii(0); self.glGetIntegerv(GL_ACTIVE_TEXTURE, ctypes.byref(prev_act))
        self.glActiveTexture(GL_TEXTURE0)
        prev_tx = ii(0); self.glGetIntegerv(GL_TEXTURE_BINDING_2D, ctypes.byref(prev_tx))
        try:
            if self._fbo:
                self.glDeleteFramebuffers(1, ctypes.byref(ui(self._fbo)))
                self._fbo = 0
            if self._depth_rb:
                self.glDeleteRenderbuffers(1, ctypes.byref(ui(self._depth_rb)))
                self._depth_rb = 0
            if self._msaa_fbo:
                self.glDeleteFramebuffers(1, ctypes.byref(ui(self._msaa_fbo)))
                self._msaa_fbo = 0
            if self._msaa_color_rb:
                self.glDeleteRenderbuffers(1, ctypes.byref(ui(self._msaa_color_rb)))
                self._msaa_color_rb = 0
            if self._msaa_depth_rb:
                self.glDeleteRenderbuffers(1, ctypes.byref(ui(self._msaa_depth_rb)))
                self._msaa_depth_rb = 0
            self._msaa_samples = 0
            if self._sdl_tex:
                if still_owned:
                    sdl2.SDL_DestroyTexture(self._sdl_tex)
                else:
                    self._sdl_tid = 0
                self._sdl_tex = None
                self._gl_color_tex = 0

            sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"linear")
            sdl_tex = sdl2.SDL_CreateTexture(
                ui_obj.renderer,
                sdl2.SDL_PIXELFORMAT_ABGR8888,
                sdl2.SDL_TEXTUREACCESS_TARGET,
                size,
                size,
            )
            if not sdl_tex:
                raise RuntimeError("SDL_CreateTexture failed for sphere FBO")
            sdl2.SDL_SetTextureBlendMode(sdl_tex, sdl2.SDL_BLENDMODE_BLEND)

            if sdl2.SDL_GL_BindTexture(sdl_tex, None, None) != 0:
                sdl2.SDL_DestroyTexture(sdl_tex)
                raise RuntimeError("SDL_GL_BindTexture failed for sphere FBO")
            gl_tid = ii(0)
            self.glGetIntegerv(GL_TEXTURE_BINDING_2D, ctypes.byref(gl_tid))
            sdl2.SDL_GL_UnbindTexture(sdl_tex)
            if not gl_tid.value:
                sdl2.SDL_DestroyTexture(sdl_tex)
                raise RuntimeError("Could not query GL texture backing for sphere SDL_Texture")

            self._sdl_tex = sdl_tex
            self._gl_color_tex = int(gl_tid.value)
            if not self._sdl_tid:
                self._sdl_tid = ui_obj._next_img_id
                ui_obj._next_img_id -= 1
            ui_obj._textures[self._sdl_tid] = sdl_tex

            rb = ui(0)
            self.glGenRenderbuffers(1, ctypes.byref(rb))
            self._depth_rb = int(rb.value)
            self.glBindRenderbuffer(GL_RENDERBUFFER, self._depth_rb)
            self.glRenderbufferStorage(GL_RENDERBUFFER, GL_DEPTH_COMPONENT24, size, size)

            fbo = ui(0)
            self.glGenFramebuffers(1, ctypes.byref(fbo))
            self._fbo = int(fbo.value)
            self.glBindFramebuffer(GL_FRAMEBUFFER, self._fbo)
            self.glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, self._gl_color_tex, 0)
            self.glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_DEPTH_ATTACHMENT, GL_RENDERBUFFER, self._depth_rb)
            status = self.glCheckFramebufferStatus(GL_FRAMEBUFFER)
            if status != GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError(f"Sphere FBO incomplete: 0x{status:X}")
            max_s = ii(0); self.glGetIntegerv(GL_MAX_SAMPLES, ctypes.byref(max_s))
            samples = min(4, int(max_s.value))
            if samples >= 2:
                mcb = ui(0); self.glGenRenderbuffers(1, ctypes.byref(mcb)); mcb_id = int(mcb.value)
                self.glBindRenderbuffer(GL_RENDERBUFFER, mcb_id)
                self.glRenderbufferStorageMultisample(GL_RENDERBUFFER, samples, GL_RGBA8, size, size)
                mdb = ui(0); self.glGenRenderbuffers(1, ctypes.byref(mdb)); mdb_id = int(mdb.value)
                self.glBindRenderbuffer(GL_RENDERBUFFER, mdb_id)
                self.glRenderbufferStorageMultisample(GL_RENDERBUFFER, samples, GL_DEPTH_COMPONENT24, size, size)
                mfbo = ui(0); self.glGenFramebuffers(1, ctypes.byref(mfbo)); mfbo_id = int(mfbo.value)
                self.glBindFramebuffer(GL_FRAMEBUFFER, mfbo_id)
                self.glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, mcb_id)
                self.glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_DEPTH_ATTACHMENT, GL_RENDERBUFFER, mdb_id)
                if self.glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE:
                    self._msaa_fbo, self._msaa_color_rb, self._msaa_depth_rb, self._msaa_samples = mfbo_id, mcb_id, mdb_id, samples
                else:
                    self.glDeleteFramebuffers(1, ctypes.byref(ui(mfbo_id)))
                    self.glDeleteRenderbuffers(1, ctypes.byref(ui(mcb_id)))
                    self.glDeleteRenderbuffers(1, ctypes.byref(ui(mdb_id)))
            self._fbo_size = size
            return True
        except Exception as exc:
            print(f"[SPHERE-GL] FBO init failed, falling back to 2D ImGui: {exc}", file=sys.stderr)
            self._failed = True
            return False
        finally:
            self.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, prev_df.value)
            self.glBindFramebuffer(GL_READ_FRAMEBUFFER, prev_rf.value)
            self.glBindRenderbuffer(GL_RENDERBUFFER, prev_rb.value)
            self.glActiveTexture(GL_TEXTURE0)
            self.glBindTexture(GL_TEXTURE_2D, prev_tx.value)
            self.glActiveTexture(prev_act.value)

    def _get_label_tex(self, label: str, is_sel: bool, col_rgb: tuple[float, float, float]) -> int:
        key = (label, is_sel, int(col_rgb[0] * 255), int(col_rgb[1] * 255), int(col_rgb[2] * 255))
        if key in self._label_cache:
            self._label_cache.move_to_end(key)
            return self._label_cache[key]
        img = np.ascontiguousarray(_render_label_rgba(label, is_sel, col_rgb), dtype=np.uint8)
        h, w = img.shape[:2]
        ii = ctypes.c_int
        prev_pbo = ii(0); self.glGetIntegerv(GL_PIXEL_UNPACK_BUFFER_BINDING, ctypes.byref(prev_pbo))
        prev_sw = ii(0); self.glGetIntegerv(GL_UNPACK_SWAP_BYTES, ctypes.byref(prev_sw))
        prev_rl = ii(0); self.glGetIntegerv(GL_UNPACK_ROW_LENGTH, ctypes.byref(prev_rl))
        prev_sr = ii(0); self.glGetIntegerv(GL_UNPACK_SKIP_ROWS, ctypes.byref(prev_sr))
        prev_sp = ii(0); self.glGetIntegerv(GL_UNPACK_SKIP_PIXELS, ctypes.byref(prev_sp))
        prev_al = ii(0); self.glGetIntegerv(GL_UNPACK_ALIGNMENT, ctypes.byref(prev_al))
        tex = ctypes.c_uint(0)
        self.glGenTextures(1, ctypes.byref(tex))
        tid = int(tex.value)
        try:
            self.glBindBuffer(GL_PIXEL_UNPACK_BUFFER, 0)
            self.glPixelStorei(GL_UNPACK_SWAP_BYTES, 0)
            self.glPixelStorei(GL_UNPACK_ROW_LENGTH, 0)
            self.glPixelStorei(GL_UNPACK_SKIP_ROWS, 0)
            self.glPixelStorei(GL_UNPACK_SKIP_PIXELS, 0)
            self.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
            self.glActiveTexture(GL_TEXTURE0)
            self.glBindTexture(GL_TEXTURE_2D, tid)
            self.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, img.ctypes.data_as(ctypes.c_void_p))
            self.glGenerateMipmap(GL_TEXTURE_2D)
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
            self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        finally:
            self.glBindBuffer(GL_PIXEL_UNPACK_BUFFER, prev_pbo.value)
            self.glPixelStorei(GL_UNPACK_SWAP_BYTES, prev_sw.value)
            self.glPixelStorei(GL_UNPACK_ROW_LENGTH, prev_rl.value)
            self.glPixelStorei(GL_UNPACK_SKIP_ROWS, prev_sr.value)
            self.glPixelStorei(GL_UNPACK_SKIP_PIXELS, prev_sp.value)
            self.glPixelStorei(GL_UNPACK_ALIGNMENT, prev_al.value)
        self._label_cache[key] = tid
        while len(self._label_cache) > 64:
            _, old_tid = self._label_cache.popitem(last=False)
            self.glDeleteTextures(1, ctypes.byref(ctypes.c_uint(old_tid)))
        return tid

    def _upload_static(self, vbo: int, data: list[float]) -> int:
        if not data:
            return 0
        arr = np.asarray(data, dtype=np.float32)
        self.glBindBuffer(GL_ARRAY_BUFFER, vbo)
        self.glBufferData(GL_ARRAY_BUFFER, arr.nbytes, arr.ctypes.data_as(ctypes.c_void_p), GL_STATIC_DRAW)
        return arr.size // 12

    def _rebuild_mesh(self, mode, nodes, selected_idx, drawer_active, drawer_kind, acc_rgba, brd_rgba, txt_rgba, half_deg) -> None:
        g_l = -math.radians(half_deg)
        g_r = math.radians(half_deg)
        ar, ag, ab = acc_rgba[0], acc_rgba[1], acc_rgba[2]
        br, bg, bb = brd_rgba[0], brd_rgba[1], brd_rgba[2]

        shell_col = (0.04 + br * 0.08, 0.03 + bg * 0.07, 0.03 + bb * 0.06, 1.0)
        wall_l_col = (0.08 + ar * 0.20, 0.08 + ag * 0.20, 0.08 + ab * 0.20, 1.0)
        wall_r_col = (0.12 + ar * 0.28, 0.12 + ag * 0.28, 0.12 + ab * 0.28, 1.0)
        rec_l_col = (0.04 + ar * 0.10, 0.04 + ag * 0.10, 0.04 + ab * 0.10, 1.0)
        rec_r_col = (0.06 + ar * 0.14, 0.06 + ag * 0.14, 0.06 + ab * 0.14, 1.0)
        pop_front_col = (0.09 + ar * 0.30, 0.09 + ag * 0.30, 0.09 + ab * 0.30, 1.0)
        pop_cap_col = (0.06 + ar * 0.22, 0.06 + ag * 0.22, 0.06 + ab * 0.22, 1.0)
        pop_side_col = (0.05 + ar * 0.18, 0.05 + ag * 0.18, 0.05 + ab * 0.18, 1.0)

        wire_col = (br, bg, bb, 0.36)
        eq_col = (ar, ag, ab, 0.44)
        lip_col = (ar, ag, ab, 0.96)
        axis_col = (ar, ag, ab, 0.65)
        dim_edge = (ar, ag, ab, 0.40)
        sel_edge = (min(1.0, ar * 1.15), min(1.0, ag * 1.15), min(1.0, ab * 1.15), 1.0)

        lit_tris: list[float] = []
        unlit_tris: list[float] = []

        n_lon, n_lat = 52, 26
        lon0, lon1 = g_r, 2.0 * math.pi + g_l
        hp = 0.5 * math.pi
        for i in range(n_lon):
            lo0 = lon0 + (lon1 - lon0) * i / n_lon
            lo1 = lon0 + (lon1 - lon0) * (i + 1) / n_lon
            for j in range(n_lat):
                la0 = -hp + math.pi * j / n_lat
                la1 = -hp + math.pi * (j + 1) / n_lat
                p00 = _sph(1.0, lo0, la0); p10 = _sph(1.0, lo1, la0)
                p11 = _sph(1.0, lo1, la1); p01 = _sph(1.0, lo0, la1)
                _push_quad(lit_tris, p00, p10, p11, p01, p00, p10, p11, p01, (0, 0), (0, 0), (0, 0), (0, 0), shell_col)

        n_w = 32
        n_l_vec = (math.cos(g_l), 0.0, -math.sin(g_l))
        n_r_vec = (-math.cos(g_r), 0.0, math.sin(g_r))
        for j in range(n_w):
            la0 = -hp + math.pi * j / n_w
            la1 = -hp + math.pi * (j + 1) / n_w
            a0 = (0.0, math.sin(la0), 0.0); a1 = (0.0, math.sin(la1), 0.0)
            l0p = _sph(1.0, g_l, la0); l1p = _sph(1.0, g_l, la1)
            r0p = _sph(1.0, g_r, la0); r1p = _sph(1.0, g_r, la1)
            _push_quad(lit_tris, l0p, a0, a1, l1p, n_l_vec, n_l_vec, n_l_vec, n_l_vec, (0, 0), (0, 0), (0, 0), (0, 0), wall_l_col)
            _push_quad(lit_tris, a0, r0p, r1p, a1, n_r_vec, n_r_vec, n_r_vec, n_r_vec, (0, 0), (0, 0), (0, 0), (0, 0), wall_r_col)

        for lat_deg in (-60.0, -30.0, 0.0, 30.0, 60.0):
            la = math.radians(lat_deg)
            col = eq_col if abs(lat_deg) < 1e-3 else wire_col
            w_line = 0.006 if abs(lat_deg) < 1e-3 else 0.004
            _push_polyline_ribbon(unlit_tris, [_sph(1.004, lon0 + (lon1 - lon0) * i / 44, la) for i in range(45)], w_line, col)
        for lon_deg in range(30, 360, 30):
            lo = math.radians(lon_deg)
            if g_l < ((lo + math.pi) % (2.0 * math.pi) - math.pi) < g_r:
                continue
            _push_polyline_ribbon(unlit_tris, [_sph(1.004, lo, -hp + math.pi * j / 36) for j in range(37)], 0.004, wire_col)

        _push_polyline_ribbon(unlit_tris, [_sph(1.006, g_l, -hp + math.pi * j / 40) for j in range(41)], 0.011, lip_col)
        _push_polyline_ribbon(unlit_tris, [_sph(1.006, g_r, -hp + math.pi * j / 40) for j in range(41)], 0.011, lip_col)
        _push_ribbon(unlit_tris, (0.0, -1.0, 0.0), (0.0, 1.0, 0.0), 0.007, axis_col)

        for old_vbo, _, _ in self._label_vbos:
            self.glDeleteBuffers(1, ctypes.byref(ctypes.c_uint(old_vbo)))
        self._label_vbos.clear()

        dlat = 0.16 if mode == "core" else (0.14 if mode == "states" else 0.12)
        for idx, (label, _ux, uy, _uz) in enumerate(nodes):
            if drawer_active and ((drawer_kind == "cores" and idx == 0) or (drawer_kind == "themes" and idx == 0) or (drawer_kind == "buttons" and idx == 4)):
                continue
            lc = math.asin(max(-0.92, min(0.92, uy)))
            la0, la1 = lc - dlat, lc + dlat
            is_sel = (not drawer_active) and (idx == selected_idx)

            if is_sel:
                r_pop = 1.035
                n_seg = 16
                for i in range(n_seg):
                    lo0 = g_l + (g_r - g_l) * i / n_seg
                    lo1 = g_l + (g_r - g_l) * (i + 1) / n_seg
                    p00 = _sph(r_pop, lo0, la0); p10 = _sph(r_pop, lo1, la0)
                    p11 = _sph(r_pop, lo1, la1); p01 = _sph(r_pop, lo0, la1)
                    _push_quad(lit_tris, p00, p10, p11, p01, p00, p10, p11, p01, (0, 0), (0, 0), (0, 0), (0, 0), pop_front_col)
                ax_t = (0.0, math.sin(la0), 0.0); ax_b = (0.0, math.sin(la1), 0.0)
                n_top, n_bot = (0.0, -1.0, 0.0), (0.0, 1.0, 0.0)
                for i in range(n_seg):
                    lo0 = g_l + (g_r - g_l) * i / n_seg
                    lo1 = g_l + (g_r - g_l) * (i + 1) / n_seg
                    _push_tri(lit_tris, ax_t, _sph(r_pop, lo0, la0), _sph(r_pop, lo1, la0), n_top, n_top, n_top, (0, 0), (0, 0), (0, 0), pop_cap_col)
                    _push_tri(lit_tris, ax_b, _sph(r_pop, lo1, la1), _sph(r_pop, lo0, la1), n_bot, n_bot, n_bot, (0, 0), (0, 0), (0, 0), pop_cap_col)
                _push_quad(lit_tris, ax_t, _sph(r_pop, g_l, la0), _sph(r_pop, g_l, la1), ax_b, n_l_vec, n_l_vec, n_l_vec, n_l_vec, (0, 0), (0, 0), (0, 0), (0, 0), pop_side_col)
                _push_quad(lit_tris, ax_t, _sph(r_pop, g_r, la0), _sph(r_pop, g_r, la1), ax_b, n_r_vec, n_r_vec, n_r_vec, n_r_vec, (0, 0), (0, 0), (0, 0), (0, 0), pop_side_col)
                for arc in (
                    [_sph(r_pop + 0.004, g_l + (g_r - g_l) * i / n_seg, la0) for i in range(n_seg + 1)],
                    [_sph(r_pop + 0.004, g_l + (g_r - g_l) * i / n_seg, la1) for i in range(n_seg + 1)],
                    [_sph(r_pop + 0.004, g_l, la0 + (la1 - la0) * j / 6) for j in range(7)],
                    [_sph(r_pop + 0.004, g_r, la0 + (la1 - la0) * j / 6) for j in range(7)],
                ):
                    _push_polyline_ribbon(unlit_tris, arc, 0.011, sel_edge)
                _push_ribbon(unlit_tris, ax_t, _sph(r_pop, g_l, la0), 0.008, sel_edge)
                _push_ribbon(unlit_tris, ax_t, _sph(r_pop, g_r, la0), 0.008, sel_edge)
                _push_ribbon(unlit_tris, ax_b, _sph(r_pop, g_l, la1), 0.008, sel_edge)
                _push_ribbon(unlit_tris, ax_b, _sph(r_pop, g_r, la1), 0.008, sel_edge)
                txt_rgb = (min(1.0, ar * 0.25 + txt_rgba[0] * 0.85), min(1.0, ag * 0.25 + txt_rgba[1] * 0.85), min(1.0, ab * 0.25 + txt_rgba[2] * 0.85))
                tid = self._get_label_tex(label, True, txt_rgb)
                q_tris: list[float] = []
                rl = r_pop + 0.007
                lla0, lla1 = la0 + (la1 - la0) * 0.14, la1 - (la1 - la0) * 0.14
                glo0, glo1 = g_l + (g_r - g_l) * 0.03, g_r - (g_r - g_l) * 0.03
                for i in range(n_seg):
                    f0, f1 = i / n_seg, (i + 1) / n_seg
                    lo0 = glo0 + (glo1 - glo0) * f0; lo1 = glo0 + (glo1 - glo0) * f1
                    p00 = _sph(rl, lo0, lla0); p10 = _sph(rl, lo1, lla0)
                    p11 = _sph(rl, lo1, lla1); p01 = _sph(rl, lo0, lla1)
                    _push_quad(q_tris, p00, p10, p11, p01, p00, p10, p11, p01, (f0, 0.0), (f1, 0.0), (f1, 1.0), (f0, 1.0), (1.0, 1.0, 1.0, 1.0))
            else:
                off = 0.005
                ol = (n_l_vec[0] * off, 0.0, n_l_vec[2] * off)
                or_ = (n_r_vec[0] * off, 0.0, n_r_vec[2] * off)
                def _add(p, o): return (p[0] + o[0], p[1] + o[1], p[2] + o[2])
                ax0 = (0.0, math.sin(la0), 0.0); ax1 = (0.0, math.sin(la1), 0.0)
                l0p = _sph(1.0, g_l, la0); l1p = _sph(1.0, g_l, la1)
                r0p = _sph(1.0, g_r, la0); r1p = _sph(1.0, g_r, la1)
                _push_quad(lit_tris, _add(l0p, ol), _add(ax0, ol), _add(ax1, ol), _add(l1p, ol), n_l_vec, n_l_vec, n_l_vec, n_l_vec, (0, 0), (0, 0), (0, 0), (0, 0), rec_l_col)
                _push_quad(lit_tris, _add(ax0, or_), _add(r0p, or_), _add(r1p, or_), _add(ax1, or_), n_r_vec, n_r_vec, n_r_vec, n_r_vec, (0, 0), (0, 0), (0, 0), (0, 0), rec_r_col)
                _push_ribbon(unlit_tris, _add(l0p, ol), _add(ax0, ol), 0.006, dim_edge)
                _push_ribbon(unlit_tris, _add(ax0, or_), _add(r0p, or_), 0.006, dim_edge)
                _push_ribbon(unlit_tris, _add(l1p, ol), _add(ax1, ol), 0.006, dim_edge)
                _push_ribbon(unlit_tris, _add(ax1, or_), _add(r1p, or_), 0.006, dim_edge)
                tid = self._get_label_tex(label, False, (txt_rgba[0], txt_rgba[1], txt_rgba[2]))
                q_tris = []
                off2 = 0.009
                ol2 = (n_l_vec[0] * off2, 0.0, n_l_vec[2] * off2)
                or2 = (n_r_vec[0] * off2, 0.0, n_r_vec[2] * off2)
                lla0, lla1 = la0 + (la1 - la0) * 0.16, la1 - (la1 - la0) * 0.16
                ax_t = (0.0, math.sin(lla0), 0.0); ax_b = (0.0, math.sin(lla1), 0.0)
                wl_t = _sph(0.95, g_l, lla0); wl_b = _sph(0.95, g_l, lla1)
                wr_t = _sph(0.95, g_r, lla0); wr_b = _sph(0.95, g_r, lla1)
                _push_quad(q_tris, _add(wl_t, ol2), _add(ax_t, ol2), _add(ax_b, ol2), _add(wl_b, ol2), n_l_vec, n_l_vec, n_l_vec, n_l_vec, (0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0), (0.86, 0.86, 0.86, 0.92))
                _push_quad(q_tris, _add(ax_t, or2), _add(wr_t, or2), _add(wr_b, or2), _add(ax_b, or2), n_r_vec, n_r_vec, n_r_vec, n_r_vec, (0.5, 0.0), (1.0, 0.0), (1.0, 1.0), (0.5, 1.0), (1.0, 1.0, 1.0, 0.92))
            lb = ctypes.c_uint(0)
            self.glGenBuffers(1, ctypes.byref(lb))
            cnt = self._upload_static(int(lb.value), q_tris)
            self._label_vbos.append((int(lb.value), cnt, tid))

        self._cnt_lit = self._upload_static(self._vbo_lit, lit_tris)
        self._cnt_unlit = self._upload_static(self._vbo_unlit, unlit_tris)

    def _draw_vbo(self, vbo: int, count: int, mode: int, tex_id: int = 0) -> None:
        if count <= 0:
            return
        stride = 12 * 4
        self.glBindBuffer(GL_ARRAY_BUFFER, vbo)
        self.glEnableVertexAttribArray(0)
        self.glVertexAttribPointer(0, 3, GL_FLOAT, 0, stride, ctypes.c_void_p(0))
        self.glEnableVertexAttribArray(1)
        self.glVertexAttribPointer(1, 3, GL_FLOAT, 0, stride, ctypes.c_void_p(12))
        self.glEnableVertexAttribArray(2)
        self.glVertexAttribPointer(2, 2, GL_FLOAT, 0, stride, ctypes.c_void_p(24))
        self.glEnableVertexAttribArray(3)
        self.glVertexAttribPointer(3, 4, GL_FLOAT, 0, stride, ctypes.c_void_p(32))
        self.glUniform1i(self._u_mode, mode)
        if mode == 2:
            self.glActiveTexture(GL_TEXTURE0)
            self.glBindTexture(GL_TEXTURE_2D, tex_id)
            self.glUniform1i(self._u_tex, 0)
        self.glDrawArrays(GL_TRIANGLES, 0, count)

    def render_carved(
        self,
        *,
        outer_r: float,
        yaw: float,
        pitch: float,
        mode: str,
        nodes: list[tuple[str, float, float, float]],
        selected_idx: int,
        drawer_active: bool,
        drawer_kind: str | None,
        acc_rgba: tuple[float, float, float, float],
        brd_rgba: tuple[float, float, float, float],
        txt_rgba: tuple[float, float, float, float],
        ui_obj=None,
        half_deg: float = 24.0,
    ) -> tuple[int, float]:
        if ui_obj is None or not getattr(ui_obj, "renderer", None):
            return 0, 0.0
        if not self._init_gl():
            return 0, 0.0
        fbo_sz = max(512, min(1024, int(outer_r * 2.4)))
        if not self._ensure_fbo(fbo_sz, ui_obj):
            return 0, 0.0

        ii, ub, ff = ctypes.c_int, ctypes.c_ubyte, ctypes.c_float
        prev_draw_fbo = ii(0); self.glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, ctypes.byref(prev_draw_fbo))
        prev_read_fbo = ii(0); self.glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, ctypes.byref(prev_read_fbo))
        prev_vp = (ii * 4)(); self.glGetIntegerv(GL_VIEWPORT, prev_vp)
        prev_prog = ii(0); self.glGetIntegerv(GL_CURRENT_PROGRAM, ctypes.byref(prev_prog))
        prev_vao = ii(0); self.glGetIntegerv(GL_VERTEX_ARRAY_BINDING, ctypes.byref(prev_vao))
        prev_vbo = ii(0); self.glGetIntegerv(GL_ARRAY_BUFFER_BINDING, ctypes.byref(prev_vbo))
        prev_act = ii(0); self.glGetIntegerv(GL_ACTIVE_TEXTURE, ctypes.byref(prev_act))
        self.glActiveTexture(GL_TEXTURE0)
        prev_tex = ii(0); self.glGetIntegerv(GL_TEXTURE_BINDING_2D, ctypes.byref(prev_tex))
        prev_depth = bool(self.glIsEnabled(GL_DEPTH_TEST))
        prev_cull = bool(self.glIsEnabled(GL_CULL_FACE))
        prev_blend = bool(self.glIsEnabled(GL_BLEND))
        prev_scissor = bool(self.glIsEnabled(GL_SCISSOR_TEST))
        prev_msaa = bool(self.glIsEnabled(GL_MULTISAMPLE))
        prev_dmask = ub(0); self.glGetBooleanv(GL_DEPTH_WRITEMASK, ctypes.byref(prev_dmask))
        prev_dfunc = ii(0); self.glGetIntegerv(GL_DEPTH_FUNC, ctypes.byref(prev_dfunc))
        prev_b_sr = ii(0); self.glGetIntegerv(GL_BLEND_SRC_RGB, ctypes.byref(prev_b_sr))
        prev_b_dr = ii(0); self.glGetIntegerv(GL_BLEND_DST_RGB, ctypes.byref(prev_b_dr))
        prev_b_sa = ii(0); self.glGetIntegerv(GL_BLEND_SRC_ALPHA, ctypes.byref(prev_b_sa))
        prev_b_da = ii(0); self.glGetIntegerv(GL_BLEND_DST_ALPHA, ctypes.byref(prev_b_da))
        prev_clr = (ff * 4)(); self.glGetFloatv(GL_COLOR_CLEAR_VALUE, prev_clr)

        try:
            key = (
                mode, selected_idx, drawer_active, drawer_kind,
                tuple(lbl for lbl, *_ in nodes),
                round(acc_rgba[0], 3), round(acc_rgba[1], 3), round(acc_rgba[2], 3),
                round(brd_rgba[0], 3), round(brd_rgba[1], 3), round(brd_rgba[2], 3),
                round(txt_rgba[0], 3), round(txt_rgba[1], 3), round(txt_rgba[2], 3),
                half_deg,
            )
            if key != self._mesh_key:
                self._rebuild_mesh(mode, nodes, selected_idx, drawer_active, drawer_kind, acc_rgba, brd_rgba, txt_rgba, half_deg)
                self._mesh_key = key

            rm = _rot_mat(yaw, pitch)
            self.glBindFramebuffer(GL_FRAMEBUFFER, self._msaa_fbo if self._msaa_fbo else self._fbo)
            (self.glEnable if self._msaa_fbo else self.glDisable)(GL_MULTISAMPLE)
            self.glViewport(0, 0, self._fbo_size, self._fbo_size)
            self.glDisable(GL_SCISSOR_TEST)
            self.glDisable(GL_CULL_FACE)
            self.glEnable(GL_DEPTH_TEST)
            self.glDepthMask(1)
            self.glDepthFunc(GL_LESS)
            self.glDisable(GL_BLEND)
            self.glClearColor(0.0, 0.0, 0.0, 0.0)
            self.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

            self.glUseProgram(self._prog)
            self.glBindVertexArray(self._vao)
            self.glUniform1f(self._u_scale, _NDC_SCALE)
            self.glUniformMatrix3fv(self._u_rot, 1, 1, rm.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))

            self._draw_vbo(self._vbo_lit, self._cnt_lit, 0)
            self.glEnable(GL_BLEND)
            self.glBlendFuncSeparate(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
            self._draw_vbo(self._vbo_unlit, self._cnt_unlit, 1)
            self.glDepthMask(0)
            self.glDepthFunc(GL_LEQUAL)
            for lvbo, lcnt, ltid in self._label_vbos:
                self._draw_vbo(lvbo, lcnt, 2, ltid)
            if self._msaa_fbo:
                self.glBindFramebuffer(GL_READ_FRAMEBUFFER, self._msaa_fbo)
                self.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, self._fbo)
                sz = self._fbo_size
                self.glBlitFramebuffer(0, 0, sz, sz, 0, 0, sz, sz, GL_COLOR_BUFFER_BIT, GL_NEAREST)

            return self._sdl_tid, outer_r / _NDC_SCALE
        finally:
            self.glBindFramebuffer(GL_DRAW_FRAMEBUFFER, prev_draw_fbo.value)
            self.glBindFramebuffer(GL_READ_FRAMEBUFFER, prev_read_fbo.value)
            self.glViewport(prev_vp[0], prev_vp[1], prev_vp[2], prev_vp[3])
            self.glUseProgram(prev_prog.value)
            self.glBindVertexArray(prev_vao.value)
            self.glBindBuffer(GL_ARRAY_BUFFER, prev_vbo.value)
            self.glActiveTexture(GL_TEXTURE0)
            self.glBindTexture(GL_TEXTURE_2D, prev_tex.value)
            self.glActiveTexture(prev_act.value)
            self.glDepthMask(prev_dmask.value)
            self.glDepthFunc(prev_dfunc.value)
            self.glBlendFuncSeparate(prev_b_sr.value, prev_b_dr.value, prev_b_sa.value, prev_b_da.value)
            self.glClearColor(prev_clr[0], prev_clr[1], prev_clr[2], prev_clr[3])
            (self.glEnable if prev_depth else self.glDisable)(GL_DEPTH_TEST)
            (self.glEnable if prev_cull else self.glDisable)(GL_CULL_FACE)
            (self.glEnable if prev_blend else self.glDisable)(GL_BLEND)
            (self.glEnable if prev_scissor else self.glDisable)(GL_SCISSOR_TEST)
            (self.glEnable if prev_msaa else self.glDisable)(GL_MULTISAMPLE)
