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

#ifdef SPK_LAYER2_CLARITY

// Local clarity needs a blurred luma plane: `Y - blur(Y)` is the detail the
// slider adds. The plane is built at most 1024 px on the long edge, so the
// Gaussian is cheap and, because its sigma is defined in *grid* pixels, the
// result is resolution independent: a preview and a full export see the same
// neighbourhood.
//
// The same entry point runs all three steps so one baked kernel serves Vulkan
// and WebGPU: mode 0 downsamples the linear print into the grid, mode 1 blurs
// horizontally, mode 2 vertically.
[[vk::binding(0, 0)]] StructuredBuffer<float> source;
[[vk::binding(1, 0)]] StructuredBuffer<uint> frame;
[[vk::binding(2, 0)]] RWStructuredBuffer<float> outputImage;

// Sigma as a fraction of the grid's long edge: 0.15 % of the picture is a
// photographic "local contrast" neighbourhood rather than a sharpen.
static const float claritySigmaFraction = 0.0015;
static const uint claritySampleTaps = 4;

float gaussianWeight(float offset, float sigma)
{
    return exp(-0.5 * (offset / sigma) * (offset / sigma));
}

[shader("compute")]
[numthreads(256, 1, 1)]
void main(uint3 thread : SV_DispatchThreadID)
{
    const uint srcWidth = frame[0], srcHeight = frame[1];
    const uint dstWidth = frame[2], dstHeight = frame[3];
    const uint mode = frame[4], radius = frame[5];
    const float sigma = asfloat(frame[6]);
    const uint i = pixelIndex(thread);
    if (i >= dstWidth * dstHeight)
        return;
    const uint x = i % dstWidth, y = i / dstWidth;
    if (mode == 0)
    {
        // Stratified 4x4 box inside the source window this grid cell covers.
        const float spanX = float(srcWidth) / float(dstWidth);
        const float spanY = float(srcHeight) / float(dstHeight);
        float total = 0.0;
        for (uint sy = 0; sy < claritySampleTaps; ++sy)
        {
            const uint py = min(srcHeight - 1, uint((float(y) + (float(sy) + 0.5) / float(claritySampleTaps)) * spanY));
            for (uint sx = 0; sx < claritySampleTaps; ++sx)
            {
                const uint px = min(srcWidth - 1, uint((float(x) + (float(sx) + 0.5) / float(claritySampleTaps)) * spanX));
                const uint at = (py * srcWidth + px) * 3;
                total += luminance(float3(source[at], source[at + 1], source[at + 2]));
            }
        }
        outputImage[i] = total / float(claritySampleTaps * claritySampleTaps);
        return;
    }
    // Separable Gaussian pass. Mode 1 walks x, mode 2 walks y.
    float weighted = 0.0, sum = 0.0;
    for (uint step = 0; step <= radius * 2u; ++step)
    {
        const int offset = int(step) - int(radius);
        const int tx = mode == 1 ? clamp(int(x) + offset, 0, int(dstWidth) - 1) : int(x);
        const int ty = mode == 2 ? clamp(int(y) + offset, 0, int(dstHeight) - 1) : int(y);
        const float weight = gaussianWeight(float(offset), max(sigma, 1e-3));
        weighted += source[uint(ty) * dstWidth + uint(tx)] * weight;
        sum += weight;
    }
    outputImage[i] = sum > 0.0 ? weighted / sum : 0.0;
}

#else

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
// Blurred luma plane for local clarity, at most 1024 px on the long edge. An
// empty grid (frame[3] == 0) means no layer asks for clarity this frame.
[[vk::binding(4, 0)]] StructuredBuffer<float> clarityGrid;

float sampleClarity(float2 uv, uint width, uint height)
{
    const uint2 bound = uint2(width - 1, height - 1);
    const float2 coord = clamp(uv * float2(width, height) - 0.5, float2(0), float2(bound));
    const uint2 cell = uint2(coord);
    const uint2 next = min(cell + uint2(1), bound);
    const float2 blend = frac(coord);
    const uint row = cell.y * width;
    const uint nextRow = next.y * width;
    return lerp(lerp(clarityGrid[row + cell.x], clarityGrid[row + next.x], blend.x),
                lerp(clarityGrid[nextRow + cell.x], clarityGrid[nextRow + next.x], blend.x), blend.y);
}
// 32 floats describe the mask: its primary shape, its grade, its WP-3C range
// restrictions. Up to four boolean components follow, each using the 24-float
// shape record below, so one evaluator serves the primary and every component.
// A mask can then be "linear minus a radial plus a brush" with a single grade.
static const uint layerStride = 128;
static const uint componentBase = 32;
static const uint componentStride = 24;
static const uint componentCount = 4;

// A luma restriction compares log2(Y / midGrey) with a slider pair mapped
// over these stops, so the UI numbers read as "stops around mid grey".
static const float rangeStopsLow = -6.0;
static const float rangeStopsSpan = 10.0;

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

// One shape's own weight. `base` points at the fields this kind reads: the
// primary shape at the layer's base, a boolean component at its own offset.
float shapeWeight(uint base, float2 uv, float aspect)
{
    // A boolean component carries its operator in the high byte of the same
    // word, so the shape code is the low byte for both the primary and a
    // component.
    const uint kind = asuint(layers[base]) & 0xFFu;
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

// The mask a layer sees: its primary shape, then each boolean component. A
// component's `kind` word carries the operator in its high byte (1 union,
// 2 intersect, 3 subtract), so the layer keeps one grade for the combined mask.
// Union is a soft screen blend so feathered edges stay smooth.
float maskWeight(uint base, float2 uv, float aspect)
{
    float weight = shapeWeight(base, uv, aspect);
    if (asuint(layers[base + 1]) != 0)
        weight = 1 - weight;
    for (uint i = 0; i < componentCount; ++i)
    {
        const uint component = base + componentBase + i * componentStride;
        const uint code = asuint(layers[component]);
        const uint operatorKind = code >> 8;
        if (operatorKind == 0)
            continue;
        float other = shapeWeight(component, uv, aspect);
        if (asuint(layers[component + 1]) != 0)
            other = 1 - other;
        if (operatorKind == 1)
            weight = weight + other - weight * other;
        else if (operatorKind == 2)
            weight *= other;
        else
            weight *= 1 - other;
    }
    return saturate(weight);
}

// Luma and colour range restrictions narrow any mask to the pixels the user
// picked. They read the pixel *before* this layer's grade, so the selection
// does not move while the sliders next to it change the picture.
float rangeWeight(uint base, float3 rgb)
{
    float inside = 1.0;
    const float low = layers[base + 25];
    const float high = layers[base + 26];
    const float feather = layers[base + 27];
    if (low > 0.0 || high < 1.0 || feather > 0.0)
    {
        const float ev = log2(max(luminance(rgb), 1e-6) / midGrey);
        const float t = saturate((ev - rangeStopsLow) / rangeStopsSpan);
        const float soft = max(feather, 1e-4);
        inside *= smoothstep(low - soft, low + soft, t) * (1.0 - smoothstep(high - soft, high + soft, t));
    }
    const float tolerance = layers[base + 29];
    if (tolerance > 0.0)
    {
        const float top = max(max(rgb.r, rgb.g), rgb.b);
        const float bottom = min(min(rgb.r, rgb.g), rgb.b);
        const float delta = top - bottom;
        float hue = 0.0;
        if (delta > 1e-6)
        {
            if (top == rgb.r) hue = 60.0 * ((rgb.g - rgb.b) / delta);
            else if (top == rgb.g) hue = 60.0 * ((rgb.b - rgb.r) / delta + 2.0);
            else hue = 60.0 * ((rgb.r - rgb.g) / delta + 4.0);
            if (hue < 0.0) hue += 360.0;
        }
        const float distance = abs(hue - layers[base + 28]);
        const float circular = min(distance, 360.0 - distance);
        const float edge = max(tolerance * 0.5, 1e-3);
        const float soft = max(edge * 0.15, 1e-3);
        inside *= 1.0 - smoothstep(edge - soft, edge + soft, circular);
        const float floorSat = layers[base + 30];
        const float saturation = top > 1e-6 ? delta / top : 0.0;
        inside *= smoothstep(floorSat - 0.02, floorSat + 0.02, saturation);
    }
    return saturate(inside);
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
    if (saturation != 0)
    {
        const float y = luminance(rgb);
        rgb = y + (rgb - y) * (1 + saturation * amount);
    }
    const float grayscale = layers[base + 24];
    if (grayscale > 0)
    {
        const float y = luminance(rgb);
        // `mix`'s x*(1-a) + y*a form, not x + (y-x)*a: at full strength the
        // channels must become the luma bit for bit, not a rounding apart.
        const float amount = saturate(grayscale * weight);
        rgb = rgb * (1 - amount) + float3(y) * amount;
    }
    return rgb;
}

// Local clarity: add back the detail the Gaussian removed, scaled by the mask
// weight, and keep the pixel's colour by scaling all three channels with the
// luminance ratio. Near black the ratio is unstable, so the detail is added
// equally instead of multiplied.
float3 applyClarity(float3 rgb, uint base, float weight, float2 uv, uint gridWidth, uint gridHeight)
{
    const float clarity = layers[base + 31];
    if (clarity == 0.0 || gridWidth <= 0 || gridHeight <= 0)
        return rgb;
    const float baseLuma = sampleClarity(uv, gridWidth, gridHeight);
    const float luma = luminance(rgb);
    const float detail = luma - baseLuma;
    const float target = luma + detail * clarity * weight;
    if (luma > 1e-4)
        return rgb * (target / luma);
    return rgb + float3((target - luma) / 3.0);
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
        // maskWeight already applies the layer's invert and its components.
        float weight = maskWeight(base, uv, aspect);
        // Restrictions narrow the visible mask; opacity only scales the grade.
        weight = saturate(weight * rangeWeight(base, rgb) * layers[base + 23]);
        rgb = gradeLocal(rgb, base, weight);
        rgb = applyClarity(rgb, base, weight, uv, frame[3], frame[4]);
    }
    image[pixel] = rgb.r;
    image[pixel + 1] = rgb.g;
    image[pixel + 2] = rgb.b;
}
#endif
#endif
