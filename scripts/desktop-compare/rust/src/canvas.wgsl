@group(0) @binding(0) var source: texture_2d<f32>;
@group(0) @binding(1) var<uniform> frame_step: u32;

@vertex
fn vertex(@builtin(vertex_index) index: u32) -> @builtin(position) vec4f {
    let triangle = array(vec2f(-1, -1), vec2f(3, -1), vec2f(-1, 3));
    return vec4f(triangle[index], 0, 1);
}

@fragment
fn stream(@builtin(position) position: vec4f) -> @location(0) vec4f {
    return textureLoad(source, vec2u(position.xy) * 2u, 0);
}

@fragment
fn fragment(@builtin(position) position: vec4f) -> @location(0) vec4f {
    let xy = vec2u(position.xy);
    if all(xy < vec2u(32)) {
        return vec4f(f32(frame_step), f32(255u - frame_step), 85, 255) / 255.0;
    }

    let sample_xy = (xy * 2u + vec2u(13, 7) * frame_step) % textureDimensions(source, 0);
    let rgb = textureLoad(source, sample_xy, 0).rgb;
    let gain = 0.75 + f32(frame_step % 9u) * 0.0625;
    return vec4f(clamp((rgb - 0.5) * gain + 0.5, vec3f(0), vec3f(1)), 1);
}
