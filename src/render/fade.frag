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
uniform vec2 oldRadius;
uniform vec2 newRadius;
varying vec2 v_coords;

// Clamp each tap to its own picture in the shared texture.
vec4 sampleAt(vec2 origin, vec2 size, vec2 coord) {
    vec2 atlas = vec2(max(before.x, after.x), before.y + after.y);
    return texture2D(tex, (origin + clamp(coord, vec2(0.5), size - 0.5)) / atlas);
}

vec4 picture(vec2 origin, vec2 size, vec2 radius) {
    vec2 p = v_coords * size;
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
    vec4 old = picture(vec2(0.0), before, oldRadius);
    if (progress == 0.0) {
        gl_FragColor = old;
    } else {
        vec4 current = picture(vec2(0.0, before.y), after, newRadius);
        gl_FragColor = mix(old, current, progress);
    }
}
