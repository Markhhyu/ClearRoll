// One separable RGB32F pass; the host and viewport share the same tap layout.
@group(0) @binding(0) var<storage, read> source: array<f32>;
@group(0) @binding(1) var<storage, read> shape: array<u32>;
@group(0) @binding(2) var<storage, read> ranges: array<u32>;
@group(0) @binding(3) var<storage, read> weights: array<f32>;
@group(0) @binding(4) var<storage, read_write> destination: array<f32>;

@compute @workgroup_size(256)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
  let width = shape[1];
  let i = id.x;
  if i >= width * shape[2] { return; }
  let x = i % width;
  let y = i / width;
  let alongX = shape[3] != 0u;
  let range = 3u * select(y, x, alongX);
  let first = ranges[range];
  let offset = ranges[range + 1u];
  let count = ranges[range + 2u];
  var at = 3u * select(first * shape[0] + x, y * shape[0] + first, alongX);
  let stride = 3u * select(shape[0], 1u, alongX);
  var color = vec3<f32>(0.0);
  for (var tap = 0u; tap < count; tap += 1u) {
    color += weights[offset + tap] * vec3<f32>(source[at], source[at + 1u], source[at + 2u]);
    at += stride;
  }
  destination[3u * i] = color.x;
  destination[3u * i + 1u] = color.y;
  destination[3u * i + 2u] = color.z;
}
