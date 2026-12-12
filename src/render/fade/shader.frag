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
uniform vec4 spread;
uniform vec2 outputSize;
varying vec2 v_coords;

// Clamp each tap to its own picture in the shared texture.
vec4 sampleAt(vec2 origin, vec2 size, vec2 coord) {
    vec2 atlas = vec2(max(before.x, after.x), before.y + after.y) + padding * vec2(2.0, 4.0);
    return texture2D(tex, (origin + clamp(coord, vec2(0.5), size - 0.5)) / atlas);
}

vec4 filtered(vec2 origin, vec2 size, vec2 p, vec2 radius) {
    if (radius == vec2(0.0)) {
        return sampleAt(origin, size, p);
    }
    vec2 other = vec2(radius.x, -radius.y);
    return 0.25 * (sampleAt(origin, size, p - radius) +
                   sampleAt(origin, size, p - other) +
                   sampleAt(origin, size, p + other) +
                   sampleAt(origin, size, p + radius));
}

vec4 row(vec2 origin, vec2 size, vec2 p, vec2 radius, vec2 dx) {
    return 0.25 * (filtered(origin, size, p - dx, radius) +
                   2.0 * filtered(origin, size, p, radius) +
                   filtered(origin, size, p + dx, radius));
}

vec4 picture(vec2 origin, vec2 size, vec4 kernel, vec2 shift) {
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
    if (shift == vec2(0.0)) {
        vec4 color = filtered(origin, size, p, radius);
        // Keep broader strokes of text clear as the finest detail softens.
        // Two-pixel differences vanish on alternating single-pixel stripes.
        // Limit the correction to the original color to avoid ringing.
        vec2 weight = vec2(equal(size, outputSize)) * radius * 0.1;
        if (weight != vec2(0.0)) {
            vec4 center = sampleAt(origin, size, p);
            vec2 dx = vec2(2.0, 0.0);
            vec2 dy = dx.yx;
            vec4 detail = weight.x * (2.0 * center - sampleAt(origin, size, p - dx)
                                                   - sampleAt(origin, size, p + dx)) +
                          weight.y * (2.0 * center - sampleAt(origin, size, p - dy)
                                                   - sampleAt(origin, size, p + dy));
            color = clamp(color + detail, min(color, center), max(color, center));
            color.rgb = min(color.rgb, vec3(color.a));
        }
        return color;
    }
    vec2 dx = vec2(shift.x, 0.0);
    vec2 dy = vec2(0.0, shift.y);
    return 0.25 * (row(origin, size, p - dy, radius, dx) +
                   2.0 * row(origin, size, p, radius, dx) +
                   row(origin, size, p + dy, radius, dx));
}

void main() {
    vec4 old = picture(vec2(0.0), before, oldFilter, spread.xy);
    if (progress == 0.0) {
        gl_FragColor = old;
    } else {
        vec4 current = picture(vec2(0.0, before.y + 2.0 * padding.y), after, newFilter, spread.zw);
        gl_FragColor = mix(old, current, progress);
    }
}
