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
    if (n == 0) {
        color = vec4(0.0, 0.0, 0.0, 1.0);
        return;
    }
    ivec2 p = ivec2(qt_TexCoord0 * vec2(960, 640));
    color = texelFetch(source, p * 2, 0);
}
