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
varying vec2 v_coords;

// The two pictures share one RGBA texture. Clamp within each picture so
// bilinear filtering cannot pick up a pixel from the other side of the seam.
vec2 pixel(vec2 size) {
    return clamp(v_coords * size, vec2(0.5), size - 0.5);
}

void main() {
    vec2 size = vec2(max(before.x, after.x), before.y + after.y);
    vec4 old = texture2D(tex, pixel(before) / size);
    vec4 current = texture2D(tex, (pixel(after) + vec2(0.0, before.y)) / size);
    gl_FragColor = mix(old, current, progress);
}
