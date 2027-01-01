#pragma parameter SCANLINE_STRENGTH "Scanline Strength" 0.28 0.0 0.8 0.02
#pragma parameter BLOOM_AUDIO "Audio Bloom" 0.25 0.0 1.0 0.05

#ifdef VERTEX
attribute vec4 VertexCoord;
attribute vec4 TexCoord;
uniform mat4 MVPMatrix;
varying vec2 vTex;

void main()
{
    gl_Position = MVPMatrix * VertexCoord;
    vTex = TexCoord.xy;
}
#endif

#ifdef FRAGMENT
uniform sampler2D Texture;
uniform vec2 InputSize;
uniform vec2 TextureSize;
uniform vec2 OutputSize;
uniform float SCANLINE_STRENGTH;
uniform float BLOOM_AUDIO;

uniform float u_vd_time;
uniform float u_vd_paused;
uniform float u_vd_audio;
uniform float u_vd_hit_pulse;
uniform float u_vd_low_hp;

varying vec2 vTex;

void main()
{
    vec2 max_uv = InputSize / max(TextureSize, vec2(1.0));
    vec2 uv = clamp(vTex, vec2(0.0), max_uv);

    // Chromatic aberration on hit pulse
    float ca = u_vd_hit_pulse * 0.008 * (0.5 + 0.5 * sin(u_vd_time * 55.0));
    vec2 uv_r = clamp(uv + vec2(ca, 0.0), vec2(0.0), max_uv);
    vec2 uv_b = clamp(uv - vec2(ca, 0.0), vec2(0.0), max_uv);

    float r = texture2D(Texture, uv_r).r;
    float g = texture2D(Texture, uv).g;
    float b = texture2D(Texture, uv_b).b;
    vec3 col = vec3(r, g, b);

    // Subtle audio-reactive phosphor bloom
    col *= 1.0 + u_vd_audio * BLOOM_AUDIO * 0.35;

    // Scanlines
    float scan = sin((vTex.y * TextureSize.y) * 3.14159265 * 2.0);
    col *= 1.0 - SCANLINE_STRENGTH * (0.5 - 0.5 * scan);

    // Vignette + hit / low-HP pulse
    vec2 norm = (uv / max(max_uv, vec2(0.0001))) * 2.0 - 1.0;
    float dist = dot(norm, norm);
    float hb = u_vd_low_hp * (0.5 + 0.5 * sin(u_vd_time * 6.5));
    float red_fx = clamp(u_vd_hit_pulse * 0.55 + hb * 0.35, 0.0, 0.85);
    col = mix(col, vec3(0.95, 0.08, 0.08), red_fx * smoothstep(0.25, 1.35, dist));

    // Desaturate & dim when paused
    if (u_vd_paused > 0.5) {
        float luma = dot(col, vec3(0.299, 0.587, 0.114));
        col = mix(col, vec3(luma) * vec3(0.78, 0.84, 0.96), 0.7);
    }

    gl_FragColor = vec4(col, 1.0);
}
#endif
