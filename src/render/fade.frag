#version 100
//_DEFINES_
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif

uniform sampler2D tex;
uniform vec2 before;
uniform vec2 after;
uniform float progress;
uniform vec4 oldFilter;
uniform vec4 newFilter;
uniform vec2 padding;
uniform vec2 extent;
varying vec2 v_coords;

// Clamp each tap to its own picture in the shared texture.
vec4 sampleAt(vec2 origin, vec2 size, vec2 coord) {
    vec2 atlas = vec2(max(before.x, after.x), before.y + after.y) + padding * vec2(2.0, 4.0);
    return texture2D(tex, (origin + clamp(coord, vec2(0.5), size - 0.5)) / atlas);
}

vec4 picture(vec2 origin, vec2 size, vec4 kernel) {
    vec2 uv = v_coords * (1.0 + 2.0 * extent) - extent;
    vec2 p = uv * size;
    // Only access the surrounding margin outside the window. Keep even
    // the last content pixel independent of any client-drawn decoration.
    if (any(greaterThan(abs(uv - 0.5), vec2(0.5)))) {
        if (any(greaterThan(abs(p - 0.5 * size), 0.5 * size + padding))) {
            return vec4(0.0);
        }
        return sampleAt(origin, size + 2.0 * padding, p + padding);
    }
    origin += padding;
    vec2 phase = fract(p - 0.5);
    p += kernel.zw * (smoothstep(vec2(0.0), vec2(1.0), phase) - phase);
    vec2 radius = kernel.xy;
    if (radius == vec2(0.0)) {
        return sampleAt(origin, size, p);
    }
    vec2 other = vec2(radius.x, -radius.y);
    return 0.25 * (sampleAt(origin, size, p - radius) +
                   sampleAt(origin, size, p - other) +
                   sampleAt(origin, size, p + other) +
                   sampleAt(origin, size, p + radius));
}

void main() {
    vec4 old = picture(vec2(0.0), before, oldFilter);
    if (progress == 0.0) {
        gl_FragColor = old;
    } else {
        vec4 current = picture(vec2(0.0, before.y + 2.0 * padding.y), after, newFilter);
        gl_FragColor = mix(old, current, progress);
    }
}
