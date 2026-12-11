const VERTEX = `#version 300 es
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

const FRAGMENT = `#version 300 es
precision highp float;
precision highp int;
uniform highp usampler2D uSource;
uniform int uLevel;
uniform vec2 uTarget;
out uvec4 color;

void main() {
  ivec2 size = textureSize(uSource, uLevel);
  vec2 span = vec2(size) / uTarget;
  vec2 first = floor(gl_FragCoord.xy) * span;
  vec2 last = first + span;
  ivec2 origin = ivec2(floor(first));
  vec4 sum = vec4(0.0);
  // A level covers up to three texels per axis when its parent is odd.
  for (int y = 0; y < 3; ++y) {
    for (int x = 0; x < 3; ++x) {
      ivec2 tap = origin + ivec2(x, y);
      vec2 weight = max(vec2(0.0), min(last, vec2(tap + 1)) - max(first, vec2(tap)));
      sum += vec4(texelFetch(uSource, min(tap, size - 1), uLevel)) * weight.x * weight.y;
    }
  }
  color = uvec4(floor(sum / (span.x * span.y) + 0.5));
}`;

/** Integer textures cannot use generateMipmap in WebGL2. Reduce into a
 * separate attachment, then blit into the destination level without feedback. */
export class GLIntegerMipmaps {
  private readonly program: WebGLProgram;
  private readonly scratch: WebGLTexture;
  private readonly read: WebGLFramebuffer;
  private readonly write: WebGLFramebuffer;
  private readonly sourceLevel: WebGLUniformLocation | null;
  private readonly targetSize: WebGLUniformLocation | null;
  private width = 0;
  private height = 0;

  constructor(private readonly gl: WebGL2RenderingContext) {
    const program = gl.createProgram()!;
    for (const [type, code] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, code);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
      gl.deleteShader(shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program);
      throw new Error('WebGL integer mip shader failed to link');
    }
    this.program = program;
    this.sourceLevel = gl.getUniformLocation(program, 'uLevel');
    this.targetSize = gl.getUniformLocation(program, 'uTarget');
    this.scratch = gl.createTexture()!;
    this.read = gl.createFramebuffer()!;
    this.write = gl.createFramebuffer()!;
  }

  generate(texture: WebGLTexture, width: number, height: number, maxLevel: number): boolean {
    const gl = this.gl;
    const firstWidth = Math.max(1, width >> 1);
    const firstHeight = Math.max(1, height >> 1);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.scratch);
    if (firstWidth !== this.width || firstHeight !== this.height) {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16UI, firstWidth, firstHeight, 0, gl.RGBA_INTEGER, gl.UNSIGNED_SHORT, null);
      this.width = firstWidth;
      this.height = firstHeight;
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.read);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.scratch, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      this.width = 0;
      this.height = 0;
      return false;
    }
    gl.useProgram(this.program);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    for (let level = 1; level <= maxLevel; level++) {
      const w = Math.max(1, width >> level);
      const h = Math.max(1, height >> level);
      gl.texImage2D(gl.TEXTURE_2D, level, gl.RGBA16UI, w, h, 0, gl.RGBA_INTEGER, gl.UNSIGNED_SHORT, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, level - 1);
      gl.viewport(0, 0, w, h);
      gl.uniform1i(this.sourceLevel, level - 1);
      gl.uniform2f(this.targetSize, w, h);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, level);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, this.write);
      gl.framebufferTexture2D(gl.DRAW_FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, level);
      gl.blitFramebuffer(0, 0, w, h, 0, 0, w, h, gl.COLOR_BUFFER_BIT, gl.NEAREST);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, this.read);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.write);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, null, 0);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, maxLevel);
    return true;
  }

  destroy(): void {
    this.gl.deleteProgram(this.program);
    this.gl.deleteTexture(this.scratch);
    this.gl.deleteFramebuffer(this.read);
    this.gl.deleteFramebuffer(this.write);
  }
}
