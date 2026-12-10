// WP-2C compiler and binding probe. Pixels are linear ProPhoto RGBA32F.
struct Layer2Params
{
    uint pixelCount;
    float globalExposure;
    float localExposure;
    float padding;
};

[[vk::binding(0, 0)]] StructuredBuffer<float4> source;
[[vk::binding(1, 0)]] StructuredBuffer<Layer2Params> params;
[[vk::binding(2, 0)]] StructuredBuffer<float> mask;
[[vk::binding(3, 0)]] RWStructuredBuffer<float4> result;

[shader("compute")]
[numthreads(64, 1, 1)]
void main(uint3 thread : SV_DispatchThreadID)
{
    // The native dispatcher folds large frames into workgroup rows.
    uint i = thread.x + thread.y * WorkgroupCount().x * 64;
    Layer2Params p = params[0];
    if (i >= p.pixelCount)
        return;

    float4 pixel = source[i];
    float gain = exp2(p.globalExposure + p.localExposure * clamp(mask[i], 0.0, 1.0));
    result[i] = float4(pixel.rgb * gain, pixel.a);
}
