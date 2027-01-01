#pragma parameter VOXEL_DEPTH "Voxel Extrusion Depth" 9.0 0.0 24.0 0.5
#pragma parameter VOXEL_SIZE "Voxel Block Size (px)" 1.0 1.0 4.0 1.0
#pragma parameter TILT_X "Camera Tilt X" 0.28 -1.0 1.0 0.05
#pragma parameter TILT_Y "Camera Tilt Y" 0.45 0.0 1.2 0.05
#pragma parameter HEIGHT_CONTRAST "Height Separation" 1.75 0.5 3.5 0.1
#pragma parameter SIDE_SHADE "Voxel Wall Shading" 0.62 0.0 0.95 0.05
#pragma parameter RIM_LIGHT "3D Edge Rim Highlight" 0.35 0.0 1.0 0.05
#pragma parameter SHADOW_STRENGTH "3D Cast Shadow" 0.50 0.0 0.9 0.05
#pragma parameter HUD_TOP_PCT "Flat HUD Top %" 0.18 0.0 0.35 0.01
#pragma parameter REACTIVE_PUNCH "Reactive Audio/Hit Punch" 0.50 0.0 1.5 0.05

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

uniform float VOXEL_DEPTH;
uniform float VOXEL_SIZE;
uniform float TILT_X;
uniform float TILT_Y;
uniform float HEIGHT_CONTRAST;
uniform float SIDE_SHADE;
uniform float RIM_LIGHT;
uniform float SHADOW_STRENGTH;
uniform float HUD_TOP_PCT;
uniform float REACTIVE_PUNCH;

uniform float u_vd_time;
uniform float u_vd_active;
uniform float u_vd_paused;
uniform float u_vd_audio;
uniform float u_vd_hit_pulse;
uniform float u_vd_low_hp;
uniform float u_vd_player_u;
uniform float u_vd_player_v;

varying vec2 vTex;

float getLuma(vec3 c) {
    return dot(c, vec3(0.299, 0.587, 0.114));
}

vec3 sampleCellColor(vec2 cell, float vSize, vec2 maxTexel, vec2 invTexSize) {
    float minPlayfieldY = max(0.5, ((u_vd_active > 0.5) ? HUD_TOP_PCT : 0.0) * maxTexel.y);
    vec2 centerTexel = clamp((cell + 0.5) * vSize, vec2(0.5, minPlayfieldY), maxTexel - vec2(0.5));
    return texture2D(Texture, centerTexel * invTexSize).rgb;
}

float sampleVoxelHeight(vec2 cell, float vSize, vec2 maxTexel, vec2 invTexSize) {
    if (((cell.y + 0.5) * vSize) < (((u_vd_active > 0.5) ? HUD_TOP_PCT : 0.0) * maxTexel.y)) {
        return 0.0;
    }

    vec3 c  = sampleCellColor(cell, vSize, maxTexel, invTexSize);
    vec3 cL = sampleCellColor(cell + vec2(-1.0,  0.0), vSize, maxTexel, invTexSize);
    vec3 cR = sampleCellColor(cell + vec2( 1.0,  0.0), vSize, maxTexel, invTexSize);
    vec3 cU = sampleCellColor(cell + vec2( 0.0, -1.0), vSize, maxTexel, invTexSize);
    vec3 cD = sampleCellColor(cell + vec2( 0.0,  1.0), vSize, maxTexel, invTexSize);

    // Smooth 5-tap luma + saturation + local detail variance
    float avgLuma = (getLuma(c) * 2.5 + getLuma(cL) + getLuma(cR) + getLuma(cU) + getLuma(cD)) / 6.5;
    float maxC = max(c.r, max(c.g, c.b));
    float minC = min(c.r, min(c.g, c.b));
    float sat = (maxC > 0.001) ? ((maxC - minC) / maxC) : 0.0;

    // Suppress flat low-saturation fills (e.g. solid white boot screens or plain skies) so logos/sprites extrude OUTWARD
    float detail = length(c - cL) + length(c - cR) + length(c - cU) + length(c - cD);
    float flatWhiteMask = smoothstep(0.82, 0.96, avgLuma) * (1.0 - smoothstep(0.05, 0.25, sat + detail));

    float rawH = clamp((avgLuma * 0.65 + sat * 0.35) * (1.0 - flatWhiteMask), 0.0, 1.0);
    float h = pow(rawH, HEIGHT_CONTRAST);

    // Quantize into 8 crisp elevation levels so flat surfaces stay flat (no micro-noise)
    return floor(clamp(h, 0.0, 1.0) * 8.0 + 0.5) / 8.0;
}

void main()
{
    vec2 max_uv = InputSize / max(TextureSize, vec2(1.0));
    vec2 invTexSize = 1.0 / max(TextureSize, vec2(1.0));
    vec2 normUV = clamp(vTex / max(max_uv, vec2(0.0001)), vec2(0.0), vec2(1.0));

    // Keep top HUD bar flat and untouched (set HUD_TOP_PCT to 0.0 for full-screen scenes)
    float activeHudTop = (u_vd_active > 0.5) ? HUD_TOP_PCT : 0.0;
    if (normUV.y < activeHudTop) {
        vec3 hudCol = texture2D(Texture, clamp(vTex, vec2(0.0), max_uv)).rgb;
        if (u_vd_paused > 0.5) {
            float l = getLuma(hudCol);
            hudCol = mix(hudCol, vec3(l) * vec3(0.78, 0.84, 0.96), 0.7);
        }
        gl_FragColor = vec4(hudCol, 1.0);
        return;
    }

    float vSize = max(1.0, floor(VOXEL_SIZE + 0.5));
    float shake = u_vd_hit_pulse * REACTIVE_PUNCH * 0.16 * sin(u_vd_time * 60.0);
    float depthScale = (VOXEL_DEPTH / vSize) * (1.0 + u_vd_audio * REACTIVE_PUNCH * 0.25 + u_vd_hit_pulse * 0.30);

    // Subtle parallax lean driven by player X position (without distorting height around the player)
    float parallaxX = 0.0;
    if (u_vd_player_u > 0.001 && u_vd_player_v > 0.001) {
        parallaxX = (u_vd_player_u - 0.5) * 0.18;
    }

    vec3 rayDir = normalize(vec3(TILT_X + parallaxX + shake, -max(TILT_Y, 0.001), -1.0));
    vec2 startPos = (normUV * InputSize) / vSize;

    // Exact 2D DDA grid traversal through voxel columns
    vec2 cell = floor(startPos);
    vec2 stepDir = sign(rayDir.xy);
    vec2 invDir = vec2(
        abs(rayDir.x) > 1e-5 ? 1.0 / abs(rayDir.x) : 1e5,
        abs(rayDir.y) > 1e-5 ? 1.0 / abs(rayDir.y) : 1e5
    );

    vec2 nextBoundary = vec2(
        rayDir.x >= 0.0 ? (cell.x + 1.0 - startPos.x) : (startPos.x - cell.x),
        rayDir.y >= 0.0 ? (cell.y + 1.0 - startPos.y) : (startPos.y - cell.y)
    );
    vec2 tMax = nextBoundary * invDir;

    float invNegZ = 1.0 / max(-rayDir.z, 1e-4);
    float t = 0.0;
    float maxT = depthScale * invNegZ;

    vec2 hitCell = cell;
    float hitZ = 0.0;
    int hitFace = 0; // 0 = top cap, 1 = X vertical wall, 2 = Y vertical wall

    const int MAX_DDA_STEPS = 64;
    for (int i = 0; i < MAX_DDA_STEPS; i++) {
        float colH = sampleVoxelHeight(cell, vSize, InputSize, invTexSize) * depthScale;
        float tTop = (depthScale - colH) * invNegZ;

        // If ray reaches colH before exiting this voxel cell horizontally, we hit the top face
        float tExit = min(tMax.x, tMax.y);
        if (tTop <= tExit) {
            t = max(t, tTop);
            hitCell = cell;
            hitZ = colH;
            hitFace = 0;
            break;
        }

        // Otherwise step across the nearest vertical grid wall into the next voxel column
        int nextFace;
        if (tMax.x < tMax.y) {
            t = tMax.x;
            tMax.x += invDir.x;
            cell.x += stepDir.x;
            nextFace = 1;
        } else {
            t = tMax.y;
            tMax.y += invDir.y;
            cell.y += stepDir.y;
            nextFace = 2;
        }

        if (t > maxT) {
            hitCell = cell;
            hitZ = 0.0;
            hitFace = 0;
            break;
        }

        // Check if our ray Z is now below the newly entered column height (vertical wall hit!)
        float rayZ = depthScale + rayDir.z * t;
        float nextColH = sampleVoxelHeight(cell, vSize, InputSize, invTexSize) * depthScale;
        if (rayZ <= nextColH) {
            hitCell = cell;
            hitZ = rayZ;
            hitFace = nextFace;
            break;
        }
    }

    vec3 col = sampleCellColor(hitCell, vSize, InputSize, invTexSize);

    if (depthScale > 0.05) {
        float heightNorm = clamp(hitZ / max(depthScale, 0.001), 0.0, 1.0);
        float hSelf = sampleVoxelHeight(hitCell, vSize, InputSize, invTexSize);

        if (hitFace == 1) {
            // Left/Right vertical extruded wall
            float wallGrad = mix(0.68, 1.04, heightNorm);
            col *= (1.0 - SIDE_SHADE) * wallGrad;
        } else if (hitFace == 2) {
            // Front vertical extruded wall
            float wallGrad = mix(0.75, 1.06, heightNorm);
            col *= (1.0 - SIDE_SHADE * 0.55) * wallGrad;
        } else {
            // Top face: NO grid lines on flat areas! Only highlight top edges where neighbor drops down
            vec2 hitPos = startPos + rayDir.xy * t;
            vec2 f = fract(hitPos);

            float hL = sampleVoxelHeight(hitCell + vec2(-1.0,  0.0), vSize, InputSize, invTexSize);
            float hU = sampleVoxelHeight(hitCell + vec2( 0.0, -1.0), vSize, InputSize, invTexSize);
            float hR = sampleVoxelHeight(hitCell + vec2( 1.0,  0.0), vSize, InputSize, invTexSize);
            float hD = sampleVoxelHeight(hitCell + vec2( 0.0,  1.0), vSize, InputSize, invTexSize);

            float topEdge = step(hU + 0.05, hSelf) * (1.0 - smoothstep(0.0, 0.25, f.y));
            float leftEdge = step(hL + 0.05, hSelf) * (1.0 - smoothstep(0.0, 0.25, f.x));
            float botEdge = step(hD + 0.05, hSelf) * smoothstep(0.75, 1.0, f.y);
            float rightEdge = step(hR + 0.05, hSelf) * smoothstep(0.75, 1.0, f.x);

            float rim = (topEdge + leftEdge) * 0.28 - (botEdge + rightEdge) * 0.22;
            col *= (1.0 + rim * RIM_LIGHT);

            // Directional drop shadow cast from taller voxels toward top-left
            if (SHADOW_STRENGTH > 0.01) {
                float s1 = sampleVoxelHeight(hitCell + vec2(-1.0, -1.0), vSize, InputSize, invTexSize);
                float s2 = sampleVoxelHeight(hitCell + vec2(-2.0, -2.0), vSize, InputSize, invTexSize);
                float occ = max(s1 - hSelf, (s2 - hSelf) * 0.6);
                if (occ > 0.08) {
                    col *= (1.0 - clamp(occ * 1.5, 0.0, 1.0) * SHADOW_STRENGTH);
                }
            }
        }

        // Subtle elevation ambient occlusion
        col *= mix(0.95, 1.0, heightNorm);
    }

    vec2 vNorm = normUV * 2.0 - 1.0;
    float dist = dot(vNorm, vNorm);
    float hb = u_vd_low_hp * (0.5 + 0.5 * sin(u_vd_time * 6.5));
    float red_fx = clamp(u_vd_hit_pulse * 0.55 + hb * 0.35, 0.0, 0.85);
    col = mix(col, vec3(0.95, 0.08, 0.08), red_fx * smoothstep(0.25, 1.35, dist));

    if (u_vd_paused > 0.5) {
        float luma = getLuma(col);
        col = mix(col, vec3(luma) * vec3(0.78, 0.84, 0.96), 0.7);
    }

    gl_FragColor = vec4(col, 1.0);
}
#endif
