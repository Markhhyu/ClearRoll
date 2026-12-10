// PV2 operates on tightly packed linear ProPhoto RGB32F. Exposure, curves,
// masks and geometry may leave the working gamut; delivery owns the clip.
static const uint workgroupSize = 256;
static const float midGrey = 0.18;

float luminance(float3 rgb)
{
    // D50 ProPhoto Y row from the colour-science matrix baked into the engine.
    return dot(rgb, float3(0.2880, 0.7119, 0.0001));
}

uint pixelIndex(uint3 thread)
{
    return thread.x + thread.y * WorkgroupCount().x * workgroupSize;
}

#ifndef SPK_LAYER2_LOCAL
[[vk::binding(0, 0)]] StructuredBuffer<float> source;
[[vk::binding(1, 0)]] StructuredBuffer<float> settings;
[[vk::binding(2, 0)]] StructuredBuffer<float> curves;
[[vk::binding(3, 0)]] StructuredBuffer<uint> frame;
[[vk::binding(4, 0)]] RWStructuredBuffer<float> outputImage;

float3 settingRGB(uint first)
{
    return float3(settings[first], settings[first + 1], settings[first + 2]);
}

float tonePosition(float value)
{
    const float x = saturate(value);
    return x <= midGrey ? 0.5 * x / midGrey : 0.5 + 0.5 * (x - midGrey) / (1 - midGrey);
}

float applyCurve(float value, uint row)
{
    // The control points cover 0..1. Continue with slope one outside the
    // table, including for the identity curves on channels without an edit.
    const float bounded = saturate(value);
    const float at = bounded * 255.0;
    const uint index = uint(at);
    const uint first = row * 256;
    return lerp(curves[first + index], curves[first + min(index + 1, 255u)], frac(at)) +
           (value - bounded);
}

float3 grade(float3 rgb, float2 uv)
{
    rgb *= settingRGB(1) * settings[4];
    const float contrast = settings[5];
    if (contrast != 0)
        rgb = midGrey + (rgb - midGrey) * (1 + contrast * 1.2);
    const float brightness = settings[6];
    if (brightness != 0)
        rgb = sign(rgb) * pow(abs(rgb), 1.0 / (1.0 + brightness * 0.8));

    const float shadowWeight = 1 - tonePosition(luminance(rgb));
    const float highlightWeight = 1 - shadowWeight;
    const float shadows = settings[9] * 0.25 * shadowWeight * shadowWeight;
    const float highlights = settings[8] * 0.25 * highlightWeight * highlightWeight;
    rgb += shadows * (1 - rgb);
    rgb += highlights * (highlights > 0 ? 1 - rgb : rgb);
    rgb = (rgb - settings[10]) / max(1.0 - settings[10] - settings[11], 0.05);

    const float y = luminance(rgb);
    if (settings[7] != 1)
        rgb = y + (rgb - y) * settings[7];
    const float position = tonePosition(y);
    const float low = (1 - position) * (1 - position);
    const float high = position * position;
    const float middle = max(1 - low - high, 0.0);
    rgb += settingRGB(16) + settingRGB(19) * low + settingRGB(22) * middle + settingRGB(25) * high;
    rgb *= 1 + settings[28] + settings[29] * low + settings[30] * middle + settings[31] * high;
    if (settings[15] != 0)
    {
        const float before = luminance(rgb);
        rgb += applyCurve(before, 1) - before;
        rgb = float3(applyCurve(rgb.r, 0), applyCurve(rgb.g, 0), applyCurve(rgb.b, 0));
        rgb = float3(applyCurve(rgb.r, 2), applyCurve(rgb.g, 3), applyCurve(rgb.b, 4));
    }
    if (settings[13] != 0)
    {
        const float falloff = smoothstep(settings[14] * 1.2, 1.5, length((uv - 0.5) * 2));
        rgb *= 1 + settings[13] * falloff * 0.9;
    }
    return rgb;
}

[shader("compute")]
[numthreads(256, 1, 1)]
void main(uint3 thread : SV_DispatchThreadID)
{
    const uint i = pixelIndex(thread);
    if (i >= frame[0])
        return;
    const uint base = i * 3;
    float3 rgb = float3(source[base], source[base + 1], source[base + 2]);
    if (settings[0] != 0)
    {
        const uint width = frame[1];
        const uint height = frame[2];
        const float2 uv = (float2(i % width, i / width) + 0.5) / float2(width, height);
        rgb = grade(rgb, uv);
    }
    outputImage[base] = rgb.r;
    outputImage[base + 1] = rgb.g;
    outputImage[base + 2] = rgb.b;
}
#else
[[vk::binding(0, 0)]] RWStructuredBuffer<float> image;
[[vk::binding(1, 0)]] StructuredBuffer<uint> frame;
[[vk::binding(2, 0)]] StructuredBuffer<float> layers;
[[vk::binding(3, 0)]] StructuredBuffer<float> masks;
static const uint layerStride = 24;

float sampleMask(uint offset, uint width, uint height, float2 uv)
{
    const uint2 bound = uint2(width - 1, height - 1);
    const float2 coord = clamp(uv * float2(width, height) - 0.5, float2(0), float2(bound));
    const uint2 cell = uint2(coord);
    const uint2 next = min(cell + uint2(1), bound);
    const float2 blend = frac(coord);
    const uint row = offset + cell.y * width;
    const uint nextRow = offset + next.y * width;
    return lerp(lerp(masks[row + cell.x], masks[row + next.x], blend.x),
                lerp(masks[nextRow + cell.x], masks[nextRow + next.x], blend.x), blend.y);
}

float maskWeight(uint base, float2 uv, float aspect)
{
    const uint kind = asuint(layers[base]);
    const float feather = layers[base + 13];
    if (kind == 0)
    {
        const float2 start = float2(layers[base + 5], layers[base + 6]);
        const float2 direction = float2(layers[base + 7], layers[base + 8]) - start;
        const float lengthSquared = dot(direction, direction);
        const float t = lengthSquared < 1e-9 ? (uv.x >= start.x ? 1.0 : 0.0)
                                              : dot(uv - start, direction) / lengthSquared;
        const float edge = clamp(feather, 0.02, 1.0);
        return smoothstep((1 - edge) * 0.5, (1 + edge) * 0.5, t);
    }
    if (kind == 1)
    {
        const float2 centre = float2(layers[base + 9], layers[base + 10]);
        const float radiusX = max(layers[base + 11], 1e-3);
        const float specifiedY = layers[base + 12];
        const float radiusY = specifiedY > 0 ? max(specifiedY, 1e-3) : radiusX / aspect;
        const float2 fromCentre = (uv - centre) / float2(1, aspect);
        const float cosine = layers[base + 21], sine = layers[base + 22];
        const float2 rotated = float2(dot(fromCentre, float2(cosine, sine)),
                                     dot(fromCentre, float2(-sine, cosine)));
        const float distance = length(rotated / float2(radiusX, max(radiusY / aspect, 1e-5)));
        return smoothstep(0.0, max(feather * 0.5, 1e-3), 1 - distance);
    }

    const uint width = asuint(layers[base + 3]), height = asuint(layers[base + 4]);
    if (width == 0 || height == 0)
        return 0;
    const float grid = sampleMask(asuint(layers[base + 2]), width, height, uv);
    const float edge = max(feather, 1e-3) * 0.25;
    return kind == 2 ? smoothstep(-edge, edge, grid) : saturate(grid);
}

float3 gradeLocal(float3 rgb, uint base, float weight)
{
    if (weight <= 1e-6)
        return rgb;
    rgb *= exp2(layers[base + 14] * weight);
    const float amount = weight * 0.01;
    const float temperature = layers[base + 17] * amount;
    const float tint = layers[base + 18] * amount;
    rgb *= float3((1 + 0.25 * temperature) * (1 + 0.05 * tint), 1 - 0.20 * tint,
                  (1 - 0.25 * temperature) * (1 + 0.05 * tint));
    const float contrast = layers[base + 15];
    if (contrast != 0)
        rgb = midGrey + (rgb - midGrey) * (1 + contrast * amount);
    const float beforeTone = luminance(rgb);
    const float low = 1 - saturate(beforeTone / midGrey);
    const float high = saturate((beforeTone - midGrey) / (1 - midGrey));
    rgb *= (1 + layers[base + 19] * amount * high) * (1 + layers[base + 20] * amount * low);
    const float saturation = layers[base + 16];
    if (saturation == 0)
        return rgb;
    const float y = luminance(rgb);
    return y + (rgb - y) * (1 + saturation * amount);
}

[shader("compute")]
[numthreads(256, 1, 1)]
void main(uint3 thread : SV_DispatchThreadID)
{
    const uint i = pixelIndex(thread);
    const uint width = frame[0], height = frame[1];
    if (i >= width * height)
        return;
    const float2 uv = (float2(i % width, i / width) + 0.5) / float2(width, height);
    const float aspect = float(width) / float(height);
    const uint pixel = i * 3;
    float3 rgb = float3(image[pixel], image[pixel + 1], image[pixel + 2]);
    for (uint layer = 0; layer < frame[2]; ++layer)
    {
        const uint base = layer * layerStride;
        const float weight = maskWeight(base, uv, aspect);
        rgb = gradeLocal(rgb, base, asuint(layers[base + 1]) != 0 ? 1 - weight : weight);
    }
    image[pixel] = rgb.r;
    image[pixel + 1] = rgb.g;
    image[pixel + 2] = rgb.b;
}
#endif
