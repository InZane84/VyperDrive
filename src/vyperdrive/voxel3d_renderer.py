"""Standalone 3D Instanced Voxel Diorama Renderer for VyperDrive."""

from __future__ import annotations

import ctypes
import math
from dataclasses import dataclass

import numpy as np
import sdl2
from imgui_bundle import imgui


@dataclass
class Voxel3DSettings:
    pitch_deg: float = -34.0
    yaw_deg: float = 16.0
    roll_deg: float = 0.0
    zoom: float = 1.45
    pan_x: float = 0.0
    pan_y: float = -0.04
    fov_deg: float = 42.0
    extrude_depth: float = 0.16
    sprite_pop_z: float = 0.08
    height_contrast: float = 1.65
    cube_gap: float = 0.0
    sun_intensity: float = 0.85
    ambient_light: float = 0.42
    hud_top_pct: float = 0.16
    auto_hud_only_active: bool = True
    reactive_audio: bool = True
    player_parallax: float = 0.35
    show_controls: bool = True


def _perspective(fov_deg: float, aspect: float, z_near: float, z_far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_deg) * 0.5)
    m = np.zeros((4, 4), dtype=np.float32)
    m[0, 0] = f / max(aspect, 1e-4)
    m[1, 1] = f
    m[2, 2] = (z_far + z_near) / (z_near - z_far)
    m[2, 3] = (2.0 * z_far * z_near) / (z_near - z_far)
    m[3, 2] = -1.0
    return m


def _rot_x(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    m = np.eye(4, dtype=np.float32)
    m[1, 1], m[1, 2] = c, -s
    m[2, 1], m[2, 2] = s, c
    return m


def _rot_y(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    m = np.eye(4, dtype=np.float32)
    m[0, 0], m[0, 2] = c, s
    m[2, 0], m[2, 2] = -s, c
    return m


def _rot_z(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    m = np.eye(4, dtype=np.float32)
    m[0, 0], m[0, 1] = c, -s
    m[1, 0], m[1, 1] = s, c
    return m


def _translate(tx: float, ty: float, tz: float) -> np.ndarray:
    m = np.eye(4, dtype=np.float32)
    m[0, 3], m[1, 3], m[2, 3] = tx, ty, tz
    return m

_CUBE_VERTS = np.array([
    -0.5, -0.5, 1.0,  0.0,  0.0,  1.0,
     0.5, -0.5, 1.0,  0.0,  0.0,  1.0,
     0.5,  0.5, 1.0,  0.0,  0.0,  1.0,
    -0.5, -0.5, 1.0,  0.0,  0.0,  1.0,
     0.5,  0.5, 1.0,  0.0,  0.0,  1.0,
    -0.5,  0.5, 1.0,  0.0,  0.0,  1.0,
    -0.5, -0.5, 0.0,  0.0, -1.0,  0.0,
     0.5, -0.5, 0.0,  0.0, -1.0,  0.0,
     0.5, -0.5, 1.0,  0.0, -1.0,  0.0,
    -0.5, -0.5, 0.0,  0.0, -1.0,  0.0,
     0.5, -0.5, 1.0,  0.0, -1.0,  0.0,
    -0.5, -0.5, 1.0,  0.0, -1.0,  0.0,
     0.5,  0.5, 0.0,  0.0,  1.0,  0.0,
    -0.5,  0.5, 0.0,  0.0,  1.0,  0.0,
    -0.5,  0.5, 1.0,  0.0,  1.0,  0.0,
     0.5,  0.5, 0.0,  0.0,  1.0,  0.0,
    -0.5,  0.5, 1.0,  0.0,  1.0,  0.0,
     0.5,  0.5, 1.0,  0.0,  1.0,  0.0,
    -0.5,  0.5, 0.0, -1.0,  0.0,  0.0,
    -0.5, -0.5, 0.0, -1.0,  0.0,  0.0,
    -0.5, -0.5, 1.0, -1.0,  0.0,  0.0,
    -0.5,  0.5, 0.0, -1.0,  0.0,  0.0,
    -0.5, -0.5, 1.0, -1.0,  0.0,  0.0,
    -0.5,  0.5, 1.0, -1.0,  0.0,  0.0,
     0.5, -0.5, 0.0,  1.0,  0.0,  0.0,
     0.5,  0.5, 0.0,  1.0,  0.0,  0.0,
     0.5,  0.5, 1.0,  1.0,  0.0,  0.0,
     0.5, -0.5, 0.0,  1.0,  0.0,  0.0,
     0.5,  0.5, 1.0,  1.0,  0.0,  0.0,
     0.5, -0.5, 1.0,  1.0,  0.0,  0.0,
    -0.5,  0.5, 0.0,  0.0,  0.0, -1.0,
     0.5,  0.5, 0.0,  0.0,  0.0, -1.0,
     0.5, -0.5, 0.0,  0.0,  0.0, -1.0,
    -0.5,  0.5, 0.0,  0.0,  0.0, -1.0,
     0.5, -0.5, 0.0,  0.0,  0.0, -1.0,
    -0.5, -0.5, 0.0,  0.0,  0.0, -1.0,
], dtype=np.float32)

_VOXEL_VS = """#version 330 core
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNormal;

uniform sampler2D uFrameTex;
uniform ivec2 uGridSize;
uniform int uBottomLeft;
uniform mat4 uMVP;
uniform float uAspect;
uniform float uExtrudeDepth;
uniform float uSpritePopZ;
uniform float uHeightContrast;
uniform float uCubeGap;
uniform float uHudTopPct;
uniform vec2 uPlayerUV;

out vec3 vColor;
out vec3 vNormal;
out vec2 vLocalUV;
out float vHeightNorm;
out float vDiscard;

float getLuma(vec3 c) {
    return dot(c, vec3(0.299, 0.587, 0.114));
}

void main() {
    int gx = gl_InstanceID % uGridSize.x;
    int gy = gl_InstanceID / uGridSize.x;

    vec2 normUV = (vec2(gx, gy) + 0.5) / vec2(uGridSize);
    if (normUV.y < uHudTopPct) {
        vDiscard = 1.0;
        gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
        return;
    }
    vDiscard = 0.0;

    int texY = (uBottomLeft == 1) ? (uGridSize.y - 1 - gy) : gy;
    ivec2 tc = clamp(ivec2(gx, texY), ivec2(0), uGridSize - ivec2(1));

    vec3 c  = texelFetch(uFrameTex, tc, 0).rgb;
    vec3 cL = texelFetch(uFrameTex, clamp(tc + ivec2(-1,  0), ivec2(0), uGridSize - 1), 0).rgb;
    vec3 cR = texelFetch(uFrameTex, clamp(tc + ivec2( 1,  0), ivec2(0), uGridSize - 1), 0).rgb;
    vec3 cU = texelFetch(uFrameTex, clamp(tc + ivec2( 0, -1), ivec2(0), uGridSize - 1), 0).rgb;
    vec3 cD = texelFetch(uFrameTex, clamp(tc + ivec2( 0,  1), ivec2(0), uGridSize - 1), 0).rgb;

    float avgLuma = (getLuma(c) * 2.5 + getLuma(cL) + getLuma(cR) + getLuma(cU) + getLuma(cD)) / 6.5;
    float maxC = max(c.r, max(c.g, c.b));
    float minC = min(c.r, min(c.g, c.b));
    float sat = (maxC > 0.001) ? ((maxC - minC) / maxC) : 0.0;

    float detail = length(c - cL) + length(c - cR) + length(c - cU) + length(c - cD);
    float flatWhite = smoothstep(0.82, 0.96, avgLuma) * (1.0 - smoothstep(0.05, 0.25, sat + detail));

    float rawH = clamp((avgLuma * 0.62 + sat * 0.38) * (1.0 - flatWhite), 0.0, 1.0);
    float h = pow(rawH, uHeightContrast);

    float spriteLayer = smoothstep(0.35, 0.78, sat * 0.7 + detail * 0.5) * (1.0 - flatWhite);
    float baseZ = spriteLayer * uSpritePopZ;
    float thickness = max(0.004, h * uExtrudeDepth);

    if (uPlayerUV.x > 0.001 && uPlayerUV.y > 0.001) {
        float d = length((normUV - uPlayerUV) * vec2(uAspect, 1.0));
        float pBoost = smoothstep(0.11, 0.03, d) * spriteLayer;
        baseZ += pBoost * uSpritePopZ * 0.65;
    }

    float cellW = (2.0 * uAspect) / float(uGridSize.x);
    float cellH = 2.0 / float(uGridSize.y);
    float effectiveGap = uCubeGap * smoothstep(0.06, 0.25, h + spriteLayer);
    float scaleFactor = clamp(1.0 - effectiveGap, 0.35, 1.0);

    vec3 worldPos;
    worldPos.x = ((normUV.x * 2.0 - 1.0) * uAspect) + aPos.x * cellW * scaleFactor;
    worldPos.y = (1.0 - normUV.y * 2.0) + aPos.y * cellH * scaleFactor;
    worldPos.z = baseZ + aPos.z * thickness;

    vColor = c;
    vNormal = aNormal;
    vLocalUV = aPos.xy + 0.5;
    vHeightNorm = clamp((baseZ + thickness) / max(uExtrudeDepth + uSpritePopZ, 1e-4), 0.0, 1.0);

    gl_Position = uMVP * vec4(worldPos, 1.0);
}
"""

_VOXEL_FS = """#version 330 core
in vec3 vColor;
in vec3 vNormal;
in vec2 vLocalUV;
in float vHeightNorm;
in float vDiscard;

uniform float uSunIntensity;
uniform float uAmbientLight;

out vec4 FragColor;

void main() {
    if (vDiscard > 0.5) {
        discard;
    }

    vec3 sunDir = normalize(vec3(-0.45, -0.55, 0.75));
    float diff = max(dot(normalize(vNormal), sunDir), 0.0);

    float faceShade = 1.0;
    if (vNormal.z < 0.5) {
        faceShade = (abs(vNormal.x) > 0.5) ? 0.66 : 0.80;
    } else {
        float edge = min(min(vLocalUV.x, 1.0 - vLocalUV.x), min(vLocalUV.y, 1.0 - vLocalUV.y));
        faceShade = mix(0.88, 1.05, smoothstep(0.0, 0.14, edge));
    }

    float lighting = (uAmbientLight + diff * uSunIntensity) * faceShade * mix(0.86, 1.08, vHeightNorm);
    FragColor = vec4(vColor * lighting, 1.0);
}
"""

_HUD_VS = """#version 330 core
layout(location = 0) in vec2 aPos;
layout(location = 1) in vec2 aTex;
uniform float uHudTopPct;
uniform int uBottomLeft;
out vec2 vUV;

void main() {
    float yTop = 1.0;
    float yBot = 1.0 - 2.0 * uHudTopPct;
    float ndcY = mix(yBot, yTop, aPos.y);
    gl_Position = vec4(aPos.x * 2.0 - 1.0, ndcY, 0.0, 1.0);

    float vCoord = mix(uHudTopPct, 0.0, aTex.y);
    vUV = vec2(aTex.x, (uBottomLeft == 1) ? (1.0 - vCoord) : vCoord);
}
"""

_HUD_FS = """#version 330 core
in vec2 vUV;
uniform sampler2D uFrameTex;
out vec4 FragColor;

void main() {
    FragColor = texture(uFrameTex, vUV);
}
"""

class Voxel3DRenderer:
    """Self-contained 3D instanced voxel renderer using ctypes OpenGL 3.3."""

    GL_TRIANGLES = 0x0004
    GL_TRIANGLE_STRIP = 0x0005
    GL_ARRAY_BUFFER = 0x8892
    GL_STATIC_DRAW = 0x88E4
    GL_FLOAT = 0x1406
    GL_VERTEX_SHADER = 0x8B31
    GL_FRAGMENT_SHADER = 0x8B30
    GL_COMPILE_STATUS = 0x8B81
    GL_LINK_STATUS = 0x8B82
    GL_TEXTURE_2D = 0x0DE1
    GL_TEXTURE0 = 0x84C0
    GL_TEXTURE_MIN_FILTER = 0x2801
    GL_TEXTURE_MAG_FILTER = 0x2800
    GL_NEAREST = 0x2600
    GL_DEPTH_TEST = 0x0B71
    GL_CULL_FACE = 0x0B44
    GL_COLOR_BUFFER_BIT = 0x00004000
    GL_DEPTH_BUFFER_BIT = 0x00000100

    def __init__(self) -> None:
        self.settings = Voxel3DSettings()
        self._ready = False
        self._failed = False
        self._prog_voxel = 0
        self._prog_hud = 0
        self._vao_cube = 0
        self._vbo_cube = 0
        self._vao_hud = 0
        self._vbo_hud = 0
        self._locs: dict[str, int] = {}

    def _proc(self, name: bytes, restype, *argtypes):
        addr = sdl2.SDL_GL_GetProcAddress(name)
        if not addr:
            raise RuntimeError(f"Missing OpenGL symbol: {name.decode()}")
        return ctypes.CFUNCTYPE(restype, *argtypes)(addr)

    def _compile_program(self, vs_src: str, fs_src: str) -> int:
        def _compile(src: str, kind: int) -> int:
            sh = self.glCreateShader(kind)
            raw = src.encode("utf-8")
            buf = ctypes.create_string_buffer(raw)
            ptr = ctypes.cast(ctypes.pointer(buf), ctypes.POINTER(ctypes.c_char))
            length = ctypes.c_int(len(raw))
            self.glShaderSource(sh, 1, ctypes.byref(ptr), ctypes.byref(length))
            self.glCompileShader(sh)
            ok = ctypes.c_int(0)
            self.glGetShaderiv(sh, self.GL_COMPILE_STATUS, ctypes.byref(ok))
            if not ok.value:
                log = ctypes.create_string_buffer(2048)
                self.glGetShaderInfoLog(sh, 2048, None, log)
                raise RuntimeError(f"Voxel3D shader error: {log.value.decode(errors='replace')}")
            return sh

        vs = _compile(vs_src, self.GL_VERTEX_SHADER)
        fs = _compile(fs_src, self.GL_FRAGMENT_SHADER)
        prog = self.glCreateProgram()
        self.glAttachShader(prog, vs)
        self.glAttachShader(prog, fs)
        self.glLinkProgram(prog)
        ok = ctypes.c_int(0)
        self.glGetProgramiv(prog, self.GL_LINK_STATUS, ctypes.byref(ok))
        if not ok.value:
            raise RuntimeError("Voxel3D shader program link failed")
        self.glDeleteShader(vs)
        self.glDeleteShader(fs)
        return prog

    def _ensure_init(self) -> bool:
        if self._ready:
            return True
        if self._failed:
            return False
        try:
            self.glCreateShader = self._proc(b"glCreateShader", ctypes.c_uint, ctypes.c_uint)
            self.glShaderSource = self._proc(
                b"glShaderSource", None, ctypes.c_uint, ctypes.c_int,
                ctypes.POINTER(ctypes.POINTER(ctypes.c_char)), ctypes.POINTER(ctypes.c_int)
            )
            self.glCompileShader = self._proc(b"glCompileShader", None, ctypes.c_uint)
            self.glGetShaderiv = self._proc(b"glGetShaderiv", None, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_int))
            self.glGetShaderInfoLog = self._proc(b"glGetShaderInfoLog", None, ctypes.c_uint, ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p)
            self.glDeleteShader = self._proc(b"glDeleteShader", None, ctypes.c_uint)
            self.glCreateProgram = self._proc(b"glCreateProgram", ctypes.c_uint)
            self.glAttachShader = self._proc(b"glAttachShader", None, ctypes.c_uint, ctypes.c_uint)
            self.glLinkProgram = self._proc(b"glLinkProgram", None, ctypes.c_uint)
            self.glGetProgramiv = self._proc(b"glGetProgramiv", None, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_int))
            self.glUseProgram = self._proc(b"glUseProgram", None, ctypes.c_uint)
            self.glGetUniformLocation = self._proc(b"glGetUniformLocation", ctypes.c_int, ctypes.c_uint, ctypes.c_char_p)
            self.glUniform1i = self._proc(b"glUniform1i", None, ctypes.c_int, ctypes.c_int)
            self.glUniform1f = self._proc(b"glUniform1f", None, ctypes.c_int, ctypes.c_float)
            self.glUniform2i = self._proc(b"glUniform2i", None, ctypes.c_int, ctypes.c_int, ctypes.c_int)
            self.glUniform2f = self._proc(b"glUniform2f", None, ctypes.c_int, ctypes.c_float, ctypes.c_float)
            self.glUniformMatrix4fv = self._proc(b"glUniformMatrix4fv", None, ctypes.c_int, ctypes.c_int, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_float))
            self.glGenVertexArrays = self._proc(b"glGenVertexArrays", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint))
            self.glBindVertexArray = self._proc(b"glBindVertexArray", None, ctypes.c_uint)
            self.glGenBuffers = self._proc(b"glGenBuffers", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint))
            self.glBindBuffer = self._proc(b"glBindBuffer", None, ctypes.c_uint, ctypes.c_uint)
            self.glBufferData = self._proc(b"glBufferData", None, ctypes.c_uint, ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint)
            self.glEnableVertexAttribArray = self._proc(b"glEnableVertexAttribArray", None, ctypes.c_uint)
            self.glVertexAttribPointer = self._proc(b"glVertexAttribPointer", None, ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_ubyte, ctypes.c_int, ctypes.c_void_p)
            self.glDrawArraysInstanced = self._proc(b"glDrawArraysInstanced", None, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int)
            self.glDrawArrays = self._proc(b"glDrawArrays", None, ctypes.c_uint, ctypes.c_int, ctypes.c_int)
            self.glEnable = self._proc(b"glEnable", None, ctypes.c_uint)
            self.glDisable = self._proc(b"glDisable", None, ctypes.c_uint)
            self.glClear = self._proc(b"glClear", None, ctypes.c_uint)
            self.glClearColor = self._proc(b"glClearColor", None, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float)
            self.glViewport = self._proc(b"glViewport", None, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
            self.glActiveTexture = self._proc(b"glActiveTexture", None, ctypes.c_uint)
            self.glBindTexture = self._proc(b"glBindTexture", None, ctypes.c_uint, ctypes.c_uint)
            self.glTexParameteri = self._proc(b"glTexParameteri", None, ctypes.c_uint, ctypes.c_uint, ctypes.c_int)

            self._prog_voxel = self._compile_program(_VOXEL_VS, _VOXEL_FS)
            self._prog_hud = self._compile_program(_HUD_VS, _HUD_FS)

            for uname in (
                "uFrameTex", "uGridSize", "uBottomLeft", "uMVP", "uAspect",
                "uExtrudeDepth", "uSpritePopZ", "uHeightContrast", "uCubeGap",
                "uHudTopPct", "uPlayerUV", "uSunIntensity", "uAmbientLight",
            ):
                self._locs[uname] = self.glGetUniformLocation(self._prog_voxel, uname.encode())
            for uname in ("uFrameTex", "uHudTopPct", "uBottomLeft"):
                self._locs[f"hud_{uname}"] = self.glGetUniformLocation(self._prog_hud, uname.encode())

            vao = ctypes.c_uint(0)
            vbo = ctypes.c_uint(0)
            self.glGenVertexArrays(1, ctypes.byref(vao))
            self.glGenBuffers(1, ctypes.byref(vbo))
            self._vao_cube, self._vbo_cube = vao.value, vbo.value

            self.glBindVertexArray(self._vao_cube)
            self.glBindBuffer(self.GL_ARRAY_BUFFER, self._vbo_cube)
            self.glBufferData(self.GL_ARRAY_BUFFER, _CUBE_VERTS.nbytes, _CUBE_VERTS.ctypes.data_as(ctypes.c_void_p), self.GL_STATIC_DRAW)
            stride = 6 * 4
            self.glEnableVertexAttribArray(0)
            self.glVertexAttribPointer(0, 3, self.GL_FLOAT, 0, stride, ctypes.c_void_p(0))
            self.glEnableVertexAttribArray(1)
            self.glVertexAttribPointer(1, 3, self.GL_FLOAT, 0, stride, ctypes.c_void_p(12))
            self.glBindVertexArray(0)

            hud_verts = np.array([
                0.0, 0.0, 0.0, 0.0,
                1.0, 0.0, 1.0, 0.0,
                0.0, 1.0, 0.0, 1.0,
                1.0, 1.0, 1.0, 1.0,
            ], dtype=np.float32)
            h_vao = ctypes.c_uint(0)
            h_vbo = ctypes.c_uint(0)
            self.glGenVertexArrays(1, ctypes.byref(h_vao))
            self.glGenBuffers(1, ctypes.byref(h_vbo))
            self._vao_hud, self._vbo_hud = h_vao.value, h_vbo.value

            self.glBindVertexArray(self._vao_hud)
            self.glBindBuffer(self.GL_ARRAY_BUFFER, self._vbo_hud)
            self.glBufferData(self.GL_ARRAY_BUFFER, hud_verts.nbytes, hud_verts.ctypes.data_as(ctypes.c_void_p), self.GL_STATIC_DRAW)
            self.glEnableVertexAttribArray(0)
            self.glVertexAttribPointer(0, 2, self.GL_FLOAT, 0, 16, ctypes.c_void_p(0))
            self.glEnableVertexAttribArray(1)
            self.glVertexAttribPointer(1, 2, self.GL_FLOAT, 0, 16, ctypes.c_void_p(8))
            self.glBindVertexArray(0)

            self._ready = True
            return True
        except Exception as exc:
            print(f"[VOXEL3D] Init failed: {exc}", flush=True)
            self._failed = True
            return False

    def set_image_path(self, path: str | None) -> None:
        """Queue an image file to voxelize (or None / '' to revert to live frame)."""
        self._pending_image_path = "" if not path else str(path)

    def clear_image(self) -> None:
        self._pending_image_path = ""

    @property
    def image_path(self) -> str | None:
        return getattr(self, "_image_path", None)

    def _clear_image_gl(self) -> None:
        tex = getattr(self, "_image_tex", 0)
        if tex:
            gl_del = self._proc(
                b"glDeleteTextures", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
            )
            arr = (ctypes.c_uint * 1)(int(tex))
            gl_del(1, arr)
        self._image_tex = 0
        self._image_w = 0
        self._image_h = 0
        self._image_path = None

    def _load_image_gl(self, path: str) -> bool:
        import cv2
        import numpy as np

        img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if img is None:
            print(f"[VOXEL3D] Failed to load image: {path}", flush=True)
            return False

        if img.ndim == 2:
            rgba = cv2.cvtColor(img, cv2.COLOR_GRAY2RGBA)
        elif img.shape[2] == 4:
            rgba = cv2.cvtColor(img, cv2.COLOR_BGRA2RGBA)
        else:
            rgba = cv2.cvtColor(img, cv2.COLOR_BGR2RGBA)

        h, w = rgba.shape[:2]
        max_dim = 2048
        if max(w, h) > max_dim:
            scale = max_dim / float(max(w, h))
            nw = max(1, int(round(w * scale)))
            nh = max(1, int(round(h * scale)))
            rgba = cv2.resize(rgba, (nw, nh), interpolation=cv2.INTER_AREA)
            h, w = rgba.shape[:2]

        rgba = np.ascontiguousarray(rgba, dtype=np.uint8)

        gl_bind = self._proc(
            b"glBindTexture", None, ctypes.c_uint, ctypes.c_uint
        )
        gl_gen = self._proc(
            b"glGenTextures", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        gl_param = self._proc(
            b"glTexParameteri", None, ctypes.c_uint, ctypes.c_uint, ctypes.c_int
        )
        gl_store = self._proc(
            b"glPixelStorei", None, ctypes.c_uint, ctypes.c_int
        )
        gl_img2d = self._proc(
            b"glTexImage2D",
            None,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
        )

        self._clear_image_gl()
        tex_arr = (ctypes.c_uint * 1)(0)
        gl_gen(1, tex_arr)
        tex = int(tex_arr[0])

        GL_TEX_2D = 0x0DE1
        GL_RGBA = 0x1908
        GL_UNSIGNED_BYTE = 0x1401
        GL_MIN_FILTER = 0x2801
        GL_MAG_FILTER = 0x2800
        GL_WRAP_S = 0x2802
        GL_WRAP_T = 0x2803
        GL_LINEAR = 0x2601
        GL_CLAMP_TO_EDGE = 0x812F
        GL_UNPACK_ALIGNMENT = 0x0CF5

        gl_bind(GL_TEX_2D, tex)
        gl_param(GL_TEX_2D, GL_MIN_FILTER, GL_LINEAR)
        gl_param(GL_TEX_2D, GL_MAG_FILTER, GL_LINEAR)
        gl_param(GL_TEX_2D, GL_WRAP_S, GL_CLAMP_TO_EDGE)
        gl_param(GL_TEX_2D, GL_WRAP_T, GL_CLAMP_TO_EDGE)
        gl_store(GL_UNPACK_ALIGNMENT, 1)
        gl_img2d(
            GL_TEX_2D, 0, GL_RGBA, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, rgba.ctypes.data
        )
        gl_bind(GL_TEX_2D, 0)

        self._image_tex = tex
        self._image_w = w
        self._image_h = h
        self._image_path = path
        print(f"[VOXEL3D] Loaded image for voxelizing: {path} ({w}x{h})", flush=True)
        return True

    def render(
        self,
        tex_id: int,
        tex_w: int,
        tex_h: int,
        win_w: int,
        win_h: int,
        bottom_left: bool = False,
        dst_rect: tuple[int, int, int, int] | None = None,
        state_uniforms: dict | None = None,
    ) -> None:
        _pending = getattr(self, "_pending_image_path", None)
        if _pending is not None:
            self._pending_image_path = None
            if _pending == "":
                self._clear_image_gl()
            else:
                self._load_image_gl(_pending)

        _img_tex = getattr(self, "_image_tex", 0)
        if _img_tex and getattr(self, "_image_w", 0) > 0 and getattr(self, "_image_h", 0) > 0:
            tex_id = _img_tex
            tex_w = self._image_w
            tex_h = self._image_h
            bottom_left = False

        if not tex_id or tex_w <= 0 or tex_h <= 0:
            return
        if not self._ensure_init():
            return

        s = self.settings
        su = state_uniforms or {}
        is_active_game = float(su.get("u_vd_active", 0.0)) > 0.5
        eff_hud_top = s.hud_top_pct if (not s.auto_hud_only_active or is_active_game) else 0.0

        audio_val = float(su.get("u_vd_audio", 0.0)) if s.reactive_audio else 0.0
        hit_val = float(su.get("u_vd_hit_pulse", 0.0)) if s.reactive_audio else 0.0
        pu = float(su.get("u_vd_player_u", -1.0))
        pv = float(su.get("u_vd_player_v", -1.0))

        vp_x, vp_y, vp_w, vp_h = dst_rect if dst_rect is not None else (0, 0, win_w, win_h)
        self.glViewport(0, 0, win_w, win_h)
        self.glClearColor(0.03, 0.03, 0.05, 1.0)
        self.glClear(self.GL_COLOR_BUFFER_BIT | self.GL_DEPTH_BUFFER_BIT)
        if dst_rect is not None:
            self.glViewport(vp_x, vp_y, max(1, vp_w), max(1, vp_h))

        self.glEnable(self.GL_DEPTH_TEST)
        self.glDisable(self.GL_CULL_FACE)

        vp_aspect = max(1, vp_w) / float(max(1, vp_h))
        src_aspect = tex_w / float(max(1, tex_h))

        yaw_offset = ((pu - 0.5) * 18.0 * s.player_parallax) if (pu > 0.001 and pv > 0.001) else 0.0
        cam_dist = 2.65 / max(0.35, s.zoom)

        proj = _perspective(s.fov_deg, vp_aspect, 0.05, 25.0)
        view = (
            _translate(s.pan_x, s.pan_y, -cam_dist)
            @ _rot_x(s.pitch_deg)
            @ _rot_y(s.yaw_deg + yaw_offset)
            @ _rot_z(s.roll_deg)
        )
        mvp = np.ascontiguousarray((proj @ view).T, dtype=np.float32)

        extrude = s.extrude_depth * (1.0 + audio_val * 0.25 + hit_val * 0.35)
        sprite_pop = s.sprite_pop_z * (1.0 + hit_val * 0.45)

        self.glUseProgram(self._prog_voxel)
        self.glActiveTexture(self.GL_TEXTURE0)
        self.glBindTexture(self.GL_TEXTURE_2D, tex_id)
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MIN_FILTER, self.GL_NEAREST)
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MAG_FILTER, self.GL_NEAREST)

        self.glUniform1i(self._locs["uFrameTex"], 0)
        self.glUniform2i(self._locs["uGridSize"], int(tex_w), int(tex_h))
        self.glUniform1i(self._locs["uBottomLeft"], 1 if bottom_left else 0)
        self.glUniformMatrix4fv(self._locs["uMVP"], 1, 0, mvp.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
        self.glUniform1f(self._locs["uAspect"], float(src_aspect))
        self.glUniform1f(self._locs["uExtrudeDepth"], float(extrude))
        self.glUniform1f(self._locs["uSpritePopZ"], float(sprite_pop))
        self.glUniform1f(self._locs["uHeightContrast"], float(s.height_contrast))
        self.glUniform1f(self._locs["uCubeGap"], float(s.cube_gap))
        self.glUniform1f(self._locs["uHudTopPct"], float(eff_hud_top))
        self.glUniform2f(self._locs["uPlayerUV"], float(pu), float(pv))
        self.glUniform1f(self._locs["uSunIntensity"], float(s.sun_intensity))
        self.glUniform1f(self._locs["uAmbientLight"], float(s.ambient_light))

        self.glBindVertexArray(self._vao_cube)
        self.glDrawArraysInstanced(self.GL_TRIANGLES, 0, 36, int(tex_w * tex_h))
        self.glBindVertexArray(0)

        if eff_hud_top > 0.002:
            self.glDisable(self.GL_DEPTH_TEST)
            self.glUseProgram(self._prog_hud)
            self.glUniform1i(self._locs["hud_uFrameTex"], 0)
            self.glUniform1f(self._locs["hud_uHudTopPct"], float(eff_hud_top))
            self.glUniform1i(self._locs["hud_uBottomLeft"], 1 if bottom_left else 0)
            self.glBindVertexArray(self._vao_hud)
            self.glDrawArrays(self.GL_TRIANGLE_STRIP, 0, 4)
            self.glBindVertexArray(0)

        self.glDisable(self.GL_DEPTH_TEST)
        self.glUseProgram(0)

    def _left_slider(self, label: str, val: float, vmin: float, vmax: float, fmt: str) -> float:
        imgui.align_text_to_frame_padding()
        imgui.text(label)
        imgui.same_line(165.0)
        imgui.set_next_item_width(-1.0)
        _, out = imgui.slider_float(f"##{label}", val, vmin, vmax, fmt)
        return out

    def render_imgui_window(self, open_flag: bool) -> bool:
        if not open_flag:
            return False
        s = self.settings

        # Mouse-drag camera orbit & scroll zoom on the game viewport (ignored when hovering/dragging ImGui UI)
        io = imgui.get_io()
        if not io.want_capture_mouse:
            if imgui.is_mouse_dragging(2, 2.0) or (io.key_shift and imgui.is_mouse_dragging(0, 2.0)):
                dx, dy = io.mouse_delta.x, io.mouse_delta.y
                pan_scale = 0.0025 / max(0.35, s.zoom)
                s.pan_x = max(-2.5, min(2.5, s.pan_x + dx * pan_scale))
                s.pan_y = max(-2.5, min(2.5, s.pan_y - dy * pan_scale))
            elif imgui.is_mouse_dragging(0, 2.0):
                dx, dy = io.mouse_delta.x, io.mouse_delta.y
                s.yaw_deg = max(-85.0, min(85.0, s.yaw_deg + dx * 0.25))
                s.pitch_deg = max(-85.0, min(35.0, s.pitch_deg + dy * 0.25))
            if abs(io.mouse_wheel) > 1e-4:
                s.zoom = max(0.5, min(3.5, s.zoom + io.mouse_wheel * 0.12))

        imgui.set_next_window_size((390, 445), imgui.Cond_.appearing)
        opened, keep_open = imgui.begin("3D Voxel Engine###Voxel3DEngineWin", open_flag)
        if opened:
            if imgui.button("Isometric"):
                s.pitch_deg, s.yaw_deg, s.roll_deg, s.zoom, s.pan_x, s.pan_y = -34.0, 16.0, 0.0, 1.45, 0.0, -0.04
            imgui.same_line()
            if imgui.button("Low Hero"):
                s.pitch_deg, s.yaw_deg, s.roll_deg, s.zoom, s.pan_x, s.pan_y = -52.0, 22.0, 0.0, 1.65, 0.0, -0.04
            imgui.same_line()
            if imgui.button("Tabletop"):
                s.pitch_deg, s.yaw_deg, s.roll_deg, s.zoom, s.pan_x, s.pan_y = -44.0, -18.0, 0.0, 1.50, 0.0, -0.04
            imgui.same_line()
            if imgui.button("Reset"):
                self.settings = Voxel3DSettings()
                s = self.settings
            imgui.same_line()
            imgui.text_disabled("(L-Drag: Orbit | M-Drag: Pan)")

            imgui.separator()
            s.pitch_deg = self._left_slider("Camera Pitch", s.pitch_deg, -85.0, 35.0, "%.1f deg")
            s.yaw_deg = self._left_slider("Camera Yaw", s.yaw_deg, -85.0, 85.0, "%.1f deg")
            s.roll_deg = self._left_slider("Camera Roll", s.roll_deg, -30.0, 30.0, "%.1f deg")
            s.zoom = self._left_slider("Zoom", s.zoom, 0.5, 3.5, "%.2fx")
            s.pan_x = self._left_slider("Pan X", s.pan_x, -2.5, 2.5, "%.2f")
            s.pan_y = self._left_slider("Pan Y", s.pan_y, -2.5, 2.5, "%.2f")
            s.fov_deg = self._left_slider("Perspective FOV", s.fov_deg, 20.0, 75.0, "%.0f deg")

            imgui.separator()
            s.extrude_depth = self._left_slider("Voxel Extrusion", s.extrude_depth, 0.0, 0.50, "%.3f")
            s.sprite_pop_z = self._left_slider("Sprite Z-Pop", s.sprite_pop_z, 0.0, 0.30, "%.3f")
            s.height_contrast = self._left_slider("Height Contrast", s.height_contrast, 0.5, 3.5, "%.2f")
            s.cube_gap = self._left_slider("Cube Spacing Gap", s.cube_gap, 0.0, 0.35, "%.2f")

            imgui.separator()
            s.sun_intensity = self._left_slider("3D Sun Light", s.sun_intensity, 0.0, 1.6, "%.2f")
            s.ambient_light = self._left_slider("Ambient Light", s.ambient_light, 0.1, 1.0, "%.2f")
            s.hud_top_pct = self._left_slider("Flat HUD Top %", s.hud_top_pct, 0.0, 0.35, "%.2f")
            s.player_parallax = self._left_slider("Player Follow", s.player_parallax, 0.0, 1.0, "%.2f")

            _, s.auto_hud_only_active = imgui.checkbox("Auto-HUD Only In Gameplay", s.auto_hud_only_active)
            imgui.same_line()
            _, s.reactive_audio = imgui.checkbox("Audio / Hit Z", s.reactive_audio)
        imgui.end()
        return keep_open
