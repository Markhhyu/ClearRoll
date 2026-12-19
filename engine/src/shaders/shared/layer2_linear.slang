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

// WP-3J: a fused Lut3DNode after global grading and before geometry.
// settings[57..60] = mix, edge, input, output. The optional curves suffix
// starts with DOMAIN_MIN/MAX then red-fastest interleaved CUBE entries.
// Codes: 0 linear ProPhoto, 1 ProPhoto, 2 sRGB, 3 Display P3.
// These matrices come from Colour::matrix_RGB_to_RGB(..., "CAT02") on
// spektrafilm_constants.bin. Transfer functions match core/colour.cpp.
float lookEncode(float x, uint space)
{
    if (space == 1)
        return x < 1.0 / 512.0 ? 16.0 * x : pow(max(0.0, x), 1.0 / 1.8);
    return x <= 0.0031308 ? 12.92 * x : 1.055 * pow(max(0.0, x), 1.0 / 2.4) - 0.055;
}

float lookDecode(float x, uint space)
{
    if (space == 1)
        return x < 16.0 / 512.0 ? x / 16.0 : pow(max(0.0, x), 1.8);
    return x <= 0.0031308 * 12.92 ? x / 12.92 : pow(max(0.0, (x + 0.055) / 1.055), 2.4);
}

float3 lookInput(float3 v, uint space)
{
    if (space == 0) return v;
    if (space == 2)
        v = mul(float3x3(
            2.03649172421, -0.73759065251, -0.29925986889,
           -0.22571797908,  1.22317653128,  0.00272522477,
           -0.01054512863, -0.13487984973,  1.14521015247), v);
    if (space == 3)
        v = mul(float3x3(
            1.63501492978, -0.38953906159, -0.24562707196,
           -0.15082569024,  1.15816616844, -0.00726534825,
            0.00879148485, -0.04684372384,  1.03779154804), v);
    return float3(lookEncode(v.r, space), lookEncode(v.g, space), lookEncode(v.b, space));
}

float3 lookOutput(float3 v, uint space)
{
    if (space == 0) return v;
    v = float3(lookDecode(v.r, space), lookDecode(v.g, space), lookDecode(v.b, space));
    if (space == 2)
        return mul(float3x3(
            0.52882410036, 0.33406098664, 0.13736169093,
            0.09752941485, 0.87900740940, 0.02339811752,
            0.01635990180, 0.10661249325, 0.87724851853), v);
    if (space == 3)
        return mul(float3x3(
            0.63100208510, 0.21834770782, 0.15082934236,
            0.08211936277, 0.89214321240, 0.02569664381,
           -0.00163661783, 0.03841936279, 0.96349156466), v);
    return v;
}

float3 lookTriple(uint at)
{
    return float3(curves[at], curves[at + 1], curves[at + 2]);
}

float3 lookPlane(uint at, uint row, float2 f)
{
    return lerp(lerp(lookTriple(at), lookTriple(at + 3), f.x),
                lerp(lookTriple(at + row), lookTriple(at + row + 3), f.x), f.y);
}

float3 applyLook(float3 rgb)
{
    const uint n = uint(settings[58]);
    const float3 v = lookInput(rgb, uint(settings[59]));
    const float3 lo = lookTriple(1280);
    const float3 hi = lookTriple(1283);
    // Clamp the input coordinates only. At the upper boundary use the
    // final cell with fraction 1 so all eight reads stay inside the table.
    const float3 pos = saturate((v - lo) / (hi - lo)) * float(n - 1);
    const uint3 cell = min(uint3(pos), n - 2);
    const float3 f = pos - float3(cell);
    const uint at = 1286 + 3 * (cell.x + n * (cell.y + n * cell.z));
    const float3 mapped = lerp(lookPlane(at, 3 * n, f.xy),
                               lookPlane(at + 3 * n * n, 3 * n, f.xy), f.z);
    const float3 linear = lookOutput(mapped, uint(settings[60]));
    return settings[57] == 1.0 ? linear : lerp(rgb, linear, settings[57]);
}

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

// WP-3D: the eight-band hue mixer. It is the one Layer 2 step that is not a
// per-channel or luma-weighted operation, so it works in Oklch: the pixel's hue
// picks the bands, and inside them its hue turns while its chroma and lightness
// scale. The bands are `HSL_BANDS` in adjustments.ts and the uniform order *is*
// that list: `settings[32 + band * 3 + {0,1,2}]` is hue, sat, lum in -1..1.
//
// Oklab is defined for XYZ under D65: Ottosson's M1 takes D65 tristimulus, and
// colour-science's `XYZ_to_Oklab` states the same ("input CIE XYZ tristimulus
// values must be adapted to D65"), as does this repository's `negative_hue.cpp`
// ("Oklab is defined at D65"). Linear ProPhoto's white is D50, so `hslRgbToLms`
// is colour-science's ProPhoto(D50) -> XYZ matrix followed by a CAT02 D50 -> D65
// adaptation, then Ottosson's XYZ -> LMS; `hslLmsToLab` is his M2 and the two
// other matrices are their exact inverses (built and checked with colour 0.4.7 /
// numpy: the composition matches `colour.XYZ_to_Oklab` to 4.4e-16 over 67
// patches, and a white point round trips to chroma 1.1e-4).
//
// Measured 2026-12-11 (RTX 4070 Laptop, this kernel): with the adaptation a
// neutral ramp stays within chroma 1.1e-4; without it (feeding D50 straight into
// M1) every grey would sit at chroma 0.047 / hue 77 degrees, where the orange
// band's weight is 0.80, so its saturation slider would tint every neutral.
static const float hslPi = 3.14159265358979323846;
// `settings[32 + band * 3 + channel]` is where the mixer lives in the block;
// adjustments.ts names the same slots LAYER2_HSL_OFFSET / HSL_BAND_COUNT.
static const uint hslOffset = 32;
static const uint hslBandCount = 8;
// Hue centres of the eight bands in degrees: red, orange, yellow, green, cyan,
// blue, purple, magenta. Renaming or reordering a band moves stored values, so
// this list is a wire contract exactly as HSL_BANDS is.
static const float hslCentre[8] = {29.0, 60.0, 110.0, 142.0, 195.0, 264.0, 310.0, 340.0};
// Raised cosine over +-60 degrees: 1 at the centre, 0 from 60 degrees on, and
// no crease where a band ends.
static const float hslHalfWidth = 60.0;
// A hue slider at 100 % turns the pixel 30 degrees where the band is full: far
// enough to reshape a colour, short of swapping it with its neighbour.
static const float hslHuePerUnit = 30.0;
// A near-neutral pixel must come out of the mixer untouched, bit for bit. Two
// measurements (2026-12-11, this kernel) shape the gate: the film/paper print of
// a neutral ramp is not achromatic (Oklab chroma median 0.0027, maximum 0.0058,
// hue 282 degrees), and the Oklch round trip alone shifts the low bits of
// anything it touches. So a pixel at or below `hslNeutralChroma` is returned as
// it came in, with no conversion at all, and the band weight ramps in over
// 0.01..0.02 — a step at the gate would show as a seam in a gradient leaving a
// neutral area.
//
// 0.01 is ~1/26 of a saturated sRGB red's Oklab chroma (0.257) and ~1.7x the
// strongest neutral cast the print itself shows, so it covers the pipeline's own
// neutral and still lets every colour a user would call coloured reach full
// weight. The ramp deliberately does not reach down to zero: a weight that only
// asymptotes would still move a grey by a code. The four darkest levels of that
// ramp do respond (graded chroma up to 0.0204 at hue ~170) — the print and the
// recipe colour them, they are not neutral, and only the green and cyan bands
// touch them.
static const float hslNeutralChroma = 0.01;
static const float hslFullChroma = 0.02;
// Rows of linear ProPhoto -> LMS and back (see the note above).
static const float3x3 hslRgbToLms = float3x3(
    0.7177822757, 0.3450091771, -0.0629534383,
    0.2766661774, 0.6618871788, 0.0614572849,
    0.1095779438, 0.1946031207, 0.6961222764);
static const float3x3 hslLmsToRgb = float3x3(
    1.7315261703, -0.9738774860, 0.2425685799,
    -0.7170761847, 1.9544046117, -0.2373933689,
    -0.0721020081, -0.3930598882, 1.4647100930);
// Ottosson's M2 (LMS' -> Lab, rows) and its exact inverse.
static const float3x3 hslLmsToLab = float3x3(
    0.2104542553, 0.7936177850, -0.0040720468,
    1.9779984951, -2.4285922050, 0.4505937099,
    0.0259040371, 0.7827717662, -0.8086757660);
static const float3x3 hslLabToLms = float3x3(
    0.9999999985, 0.3963377922, 0.2158037581,
    1.0000000089, -0.1055613423, -0.0638541748,
    1.0000000547, -0.0894841821, -1.2914855379);

// Signed cube root. The working gamut lets ProPhoto channels run below zero, so
// the cone response must carry the sign instead of clamping: a negative LMS has
// a real cube root and the round trip stays exact, while max(v, 0) would fold
// every out-of-gamut pixel onto zero and destroy its colour.
float3 hslCubeRoot(float3 v)
{
    return sign(v) * pow(abs(v), 1.0 / 3.0);
}

// All 24 zeros is the bypass: nothing below runs, so a document that never
// touched the mixer takes no colour-space conversion and renders bit for bit as
// it did before WP-3D.
bool hslActive()
{
    for (uint i = 0; i < hslBandCount * 3; ++i)
        if (settings[hslOffset + i] != 0.0)
            return true;
    return false;
}

float3 hslMix(float3 rgb)
{
    const float3 lab = mul(hslLmsToLab, hslCubeRoot(mul(hslRgbToLms, rgb)));
    // `max` keeps a NaN here from turning the comparison below into a coin flip;
    // a genuine length is never negative.
    const float chroma = max(length(lab.yz), 0.0);
    // Below the neutral chroma the mixer is skipped outright: no hue, no scale,
    // and no round trip, so the caller's `rgb` comes back bit for bit.
    if (chroma <= hslNeutralChroma)
        return rgb;
    // chroma > 0 here, so atan2(0, 0) — undefined in GLSL — cannot happen.
    float hue = atan2(lab.z, lab.y) * (180.0 / hslPi);
    if (hue < 0.0)
        hue += 360.0;
    const float reach = smoothstep(hslNeutralChroma, hslFullChroma, chroma);
    // Bands add their hue turn and multiply their chroma and lightness: two
    // overlapping windows are the same as applying the two bands in turn.
    float turned = hue;
    float chromaScale = 1.0;
    float lightnessScale = 1.0;
    for (uint band = 0; band < hslBandCount; ++band)
    {
        float away = abs(hue - hslCentre[band]);
        away = min(away, 360.0 - away);
        const float weight = reach * (0.5 + 0.5 * cos(hslPi * min(1.0, away / hslHalfWidth)));
        turned += settings[hslOffset + band * 3] * hslHuePerUnit * weight;
        chromaScale *= 1.0 + settings[hslOffset + band * 3 + 1] * weight;
        lightnessScale *= 1.0 + settings[hslOffset + band * 3 + 2] * weight;
    }
    // Nothing moved: no band this pixel's hue reaches carries a slider (or the
    // ones that do cancel exactly). Return the caller's own rgb rather than a
    // reconstruction — the Oklch round trip alone leaves 1-2 ULP, which is a
    // 0.02-0.05 code difference here, and "this pixel is not in that band" has
    // to mean bit for bit, not "within a code". -0.0 == 0.0 in GLSL, so the
    // comparisons are safe for a hue that came back as -0.
    if (turned == hue && chromaScale == 1.0 && lightnessScale == 1.0)
        return rgb;
    const float radians = turned * (hslPi / 180.0);
    const float3 mixed = float3(lab.x * lightnessScale, chroma * chromaScale * cos(radians),
                                chroma * chromaScale * sin(radians));
    const float3 lms = mul(hslLabToLms, mixed);
    return mul(hslLmsToRgb, lms * lms * lms);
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
    // WP-3D balance: the three colour wheels below split the print at
    // `position`, and the slider moves that split towards the shadows (`-100`)
    // or the highlights (`+100`), so the same wheels grade a different range.
    // It is a rendering parameter, not a display control, so 0 has to be the
    // identity: the zero case branches straight back to `tonePosition(y)` — a
    // product plus a clamp would be the same value here, but the state has to
    // be provably the pre-slider one, and a document that never touched it has
    // to render bit for bit as before. 0.35 is the full travel at +-100 %:
    // enough that the three zones clearly act on different ranges, short of
    // pushing one band off the scale at either end.
    //
    // `settings[56]` is `LAYER2_BALANCE_OFFSET` in adjustments.ts: the
    // colour-balance `balance / 100`, clamped to -1..1 by the host.
    const float balance = settings[56];
    const float position = balance == 0.0
        ? tonePosition(y)
        : clamp(tonePosition(y) + balance * 0.35, 0.0, 1.0);
    const float low = (1 - position) * (1 - position);
    const float high = position * position;
    const float middle = max(1 - low - high, 0.0);
    rgb += settingRGB(16) + settingRGB(19) * low + settingRGB(22) * middle + settingRGB(25) * high;
    rgb *= 1 + settings[28] + settings[29] * low + settings[30] * middle + settings[31] * high;
    // The mixer sits with the other colour steps: after the per-zone balance,
    // so the bands read the colour the balance produced, and before the curves,
    // so a curve still shapes the mixed result. Its all-zero bypass is inside.
    if (hslActive())
        rgb = hslMix(rgb);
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
        if (settings[57] > 0)
            rgb = applyLook(rgb);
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

// Stroke records follow the original SDF (pack_refinements). Distances are
// fractions of frame width. Evaluate each polyline once, even at joins where
// multiple segments cover the pixel, then apply its operation in draw order.
float visibleShape(uint base, float2 uv, float aspect)
{
    float weight = shapeWeight(base, uv, aspect);
    if (asuint(layers[base + 1]) != 0)
        weight = 1 - weight;
    if ((asuint(layers[base]) & 255u) != 2u)
        return weight;

    const uint strokes = uint(layers[base + 5]);
    uint record = asuint(layers[base + 2]) + asuint(layers[base + 3]) * asuint(layers[base + 4]);
    const float2 metric = float2(1, 1 / aspect);
    for (uint s = 0; s < strokes; ++s)
    {
        const uint start = record;
        const uint count = uint(masks[start]);
        record += 7 + count * 2;
        const float signedRadius = masks[start + 1];
        if (signedRadius < 0 ? weight == 0 : weight == 1)
            continue;
        const float radius = abs(signedRadius);
        const float2 pad = float2(radius, radius * aspect);
        const float2 lo = float2(masks[start + 3], masks[start + 4]);
        const float2 hi = float2(masks[start + 5], masks[start + 6]);
        if (any(uv < lo - pad) || any(uv > hi + pad))
            continue;

        const float feather = masks[start + 2];
        // Once a segment covers the pixel fully no later segment of this
        // same stroke can increase coverage. Subsequent strokes still run.
        const float inner = max(0.0, radius - feather);
        float2 prev = (float2(masks[start + 7], masks[start + 8]) - uv) * metric;
        float closest = dot(prev, prev);
        for (uint j = 1; j < count && closest > inner * inner; ++j)
        {
            const uint i = start + 7 + j * 2;
            const float2 pt = (float2(masks[i], masks[i + 1]) - uv) * metric;
            const float2 segment = pt - prev;
            const float len2 = dot(segment, segment);
            const float t = len2 < 1e-12 ? 0 : saturate(-dot(prev, segment) / len2);
            const float2 delta = prev + segment * t;
            closest = min(closest, min(dot(pt, pt), dot(delta, delta)));
            prev = pt;
        }
        if (closest < radius * radius)
        {
            const float cover = smoothstep(0.0, feather, radius - sqrt(closest));
            weight = signedRadius < 0 ? weight * (1 - cover) : max(weight, cover);
        }
    }
    return weight;
}

// The mask a layer sees: its primary shape, then each boolean component. A
// component's `kind` word carries the operator in its high byte (1 union,
// 2 intersect, 3 subtract), so the layer keeps one grade for the combined mask.
// Union is a soft screen blend so feathered edges stay smooth.
float maskWeight(uint base, float2 uv, float aspect)
{
    float weight = visibleShape(base, uv, aspect);
    for (uint i = 0; i < componentCount; ++i)
    {
        const uint component = base + componentBase + i * componentStride;
        const uint code = asuint(layers[component]);
        const uint operatorKind = code >> 8;
        if (operatorKind == 0)
            continue;
        float other = visibleShape(component, uv, aspect);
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
