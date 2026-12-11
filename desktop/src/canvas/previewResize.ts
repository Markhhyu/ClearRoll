// The viewport uses the same clipped, normalized Mitchell B=C=1/3
// footprint as the Vulkan host's view_resize.cpp.
export function previewResizeTaps(sourceSize: number, targetSize: number) {
  const ratio = sourceSize / targetSize;
  const radius = 2 * ratio;
  const ranges = new Uint32Array(targetSize * 3);
  const weights: number[] = [];
  for (let target = 0; target < targetSize; target++) {
    const center = (target + 0.5) * ratio - 0.5;
    const first = Math.max(0, Math.ceil(center - radius));
    const end = Math.min(sourceSize, Math.floor(center + radius) + 1);
    const offset = weights.length;
    let sum = 0;
    for (let source = first; source < end; source++) {
      const x = Math.abs((source - center) / ratio);
      const weight = x < 1
        ? ((21 * x - 36) * x * x + 16) / 18
        : x < 2 ? (((-7 * x + 36) * x - 60) * x + 32) / 18 : 0;
      weights.push(Math.fround(weight));
      sum += weight;
    }
    for (let tap = offset; tap < weights.length; tap++) weights[tap] = weights[tap]! / sum;
    ranges.set([first, offset, end - first], target * 3);
  }
  return { ranges, weights: new Float32Array(weights) };
}
