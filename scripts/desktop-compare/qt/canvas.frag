#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 color;
layout(std140, binding = 0) uniform Params {
    mat4 qt_Matrix;
    float qt_Opacity;
    int n;
};
layout(binding = 1) uniform sampler2D source;

void main()
{
    ivec2 p = ivec2(qt_TexCoord0 * vec2(960, 640));
    if (p.x < 32 && p.y < 32) {
        color = vec4(vec3(n, 255 - n, 85) / 255.0, 1.0);
        return;
    }
    ivec2 s = (2 * p + ivec2(13, 7) * n) % ivec2(1920, 1280);
    vec3 rgb = texelFetch(source, s, 0).rgb;
    float g = 0.75 + float(n % 9) * 0.0625;
    color = vec4(clamp((rgb - 0.5) * g + 0.5, 0.0, 1.0), 1.0);
}
