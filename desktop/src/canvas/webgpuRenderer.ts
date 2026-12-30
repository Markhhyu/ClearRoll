import { type Adjustments, CURVE_TABLE_SIZE, SRGB_MID_GREY, curveTables, layer2Uniforms } from '@shared/adjustments';
import { GEOMETRY_DEFAULT, uniform } from '@shared/geometry';
import type { DisplaySpace } from '@shared/protocol';
import type { DisplayImage } from '@shared/displayImage';
import { previewSpace } from '../image/colorSpace';
import { processedImageMap, type DrawState } from './glRenderer';
import type { Histogram } from './histogram-core';
import type { CanvasRenderer } from './renderer';
import { HDR_PREVIEW_MAX_CODE, LinearPreview } from './linearPreview';
import { mipLevelCount, WebGPUMipmaps } from './webgpuMipmaps';
import type { PackLut } from '../ports/packs';
import type { LinearPreviewInput } from '@shared/linearViewport';
import {
  GPU_BUFFER_USAGE,
  GPU_MAP_MODE,
  GPU_TEXTURE_USAGE,
  type GpuBindGroupLayoutLike,
  type GpuBindGroupLike,
  type GpuBufferLike,
  type GpuCommandEncoderLike,
  type GpuCanvasConfigurationLike,
  type GpuCanvasContextLike,
  type GpuComputePipelineLike,
  type GpuDeviceLike,
  type GpuNavigatorLike,
  type GpuPipelineLayoutLike,
  type GpuRenderPipelineLike,
  type GpuSamplerLike,
  type GpuShaderModuleLike,
  type GpuTextureLike,
} from './webgpuTypes';

export const UNIFORM_FLOATS = 84; // 21 x vec4<f32> = 336 bytes
const HISTOGRAM_BINS = 256;
// 1024 RGBY bins + 4 extra slots (1024 = clippedLowAny, 1025 = clippedHighAny; 16-byte aligned).
const HISTOGRAM_U32_COUNT = HISTOGRAM_BINS * 4 + 4;
const HISTOGRAM_BYTES = HISTOGRAM_U32_COUNT * 4;
const ZERO_HIST_BINS = new Uint32Array(HISTOGRAM_U32_COUNT);

export const WGSL_HISTOGRAM_SHADER = /* wgsl */ `
@group(0) @binding(0) var srcTex: texture_2d<f32>;
@group(0) @binding(1) var<storage, read_write> globalBins: array<atomic<u32>, 1028>;

var<workgroup> localBins: array<atomic<u32>, 1028>;

@compute @workgroup_size(16, 16)
fn cs_main(
  @builtin(global_invocation_id) gid: vec3<u32>,
  @builtin(local_invocation_index) lid: u32,
) {
  for (var i = lid; i < 1028u; i += 256u) {
    atomicStore(&localBins[i], 0u);
  }
  workgroupBarrier();

  let dims = textureDimensions(srcTex, 0);
  if (gid.x < dims.x && gid.y < dims.y) {
    let px = textureLoad(srcTex, vec2<i32>(gid.xy), 0);
    let r = u32(clamp(round(px.r * 255.0), 0.0, 255.0));
    let g = u32(clamp(round(px.g * 255.0), 0.0, 255.0));
    let b = u32(clamp(round(px.b * 255.0), 0.0, 255.0));
    let y = u32(clamp(round(0.2126 * f32(r) + 0.7152 * f32(g) + 0.0722 * f32(b)), 0.0, 255.0));
    atomicAdd(&localBins[r], 1u);
    atomicAdd(&localBins[256u + g], 1u);
    atomicAdd(&localBins[512u + b], 1u);
    atomicAdd(&localBins[768u + y], 1u);
    if (r == 0u || g == 0u || b == 0u) {
      atomicAdd(&localBins[1024u], 1u);
    }
    if (r == 255u || g == 255u || b == 255u) {
      atomicAdd(&localBins[1025u], 1u);
    }
  }
  workgroupBarrier();

  for (var i = lid; i < 1028u; i += 256u) {
    let count = atomicLoad(&localBins[i]);
    if (count > 0u) {
      atomicAdd(&globalBins[i], count);
    }
  }
}
`;

// Column-major D65 Display P3 -> linear sRGB matrix (CSS Color 4 / glRenderer.ts).
export const P3_TO_SRGB = new Float32Array([
  1.2249401763, -0.0420569547, -0.0196375546,
  -0.2249401763, 1.0420569547, -0.0786360456,
  0.0, 0.0, 1.0982736001,
]);

// Column-major D65 linear sRGB -> Display P3 inverse matrix.
export const SRGB_TO_P3 = new Float32Array([
  0.8224619687, 0.0331941988, 0.0170826307,
  0.1775380313, 0.9668058012, 0.0723974407,
  0.0, 0.0, 0.9105199286,
]);

export const WGSL_SHADER = /* wgsl */ `
struct Uniforms {
  u0: vec4<f32>,  // viewport.w, viewport.h, offset.x, offset.y
  u1: vec4<f32>,  // outSize.w, outSize.h, offscreen, surround
  u2: vec4<f32>,  // hasImage, hasOriginal, imageWide, originalWide
  u3: vec4<f32>,  // imageProcessed, imageSpace, originalSpace, outputSpace
  u4: vec4<f32>,  // compare, split, editingCrop, hdrExtended
  u5: vec4<f32>,  // imageMap col 0
  u6: vec4<f32>,  // imageMap col 1, extended linear draft
  u7: vec4<f32>,  // imageMap col 2
  u8: vec4<f32>,  // gCentre.xy, gHalf.xy
  u9: vec4<f32>,  // gCosSin.xy, gPixelRatio.xy
  u10: vec4<f32>, // gTurns, gFlips, gActive, lMidGrey
  u11: vec4<f32>, // cCentre.xy, cHalf.xy
  u12: vec4<f32>, // cCosSin.xy, lEnabled, lCurves
  u13: vec4<f32>, // lWb.xyz, lExposure
  u14: vec4<f32>, // lContrast, lBrightness, lSaturation, lHighlights
  u15: vec4<f32>, // lShadows, lBlack, lWhite, lVignetteAmount
  u16: vec4<f32>, // lVignetteMid, lCbMaster.xyz
  u17: vec4<f32>, // lCbShadows.xyz, 0
  u18: vec4<f32>, // lCbMidtones.xyz, 0
  u19: vec4<f32>, // lCbHighlights.xyz, 0
  u20: vec4<f32>, // lCbLum.xyzw
};

@group(0) @binding(0) var<uniform> u: Uniforms;
@group(0) @binding(1) var uLinearSampler: sampler;
@group(0) @binding(2) var uImage: texture_2d<f32>;
@group(0) @binding(3) var uOriginal: texture_2d<f32>;
@group(0) @binding(4) var uImage16: texture_2d<u32>;
@group(0) @binding(5) var uOriginal16: texture_2d<u32>;
@group(0) @binding(6) var uCurves: texture_2d<f32>;

struct VsOut {
  @builtin(position) pos: vec4<f32>,
  @location(0) uv: vec2<f32>,
};

@vertex
fn vs_main(@builtin(vertex_index) vid: u32) -> VsOut {
  var positions = array<vec2<f32>, 6>(
    vec2<f32>(-1.0, -1.0),
    vec2<f32>( 1.0, -1.0),
    vec2<f32>(-1.0,  1.0),
    vec2<f32>(-1.0,  1.0),
    vec2<f32>( 1.0, -1.0),
    vec2<f32>( 1.0,  1.0),
  );
  let p = positions[vid];
  var out: VsOut;
  out.pos = vec4<f32>(p, 0.0, 1.0);
  out.uv = vec2<f32>(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5);
  return out;
}

fn sample16Level(tex: texture_2d<u32>, uv: vec2<f32>, level: i32) -> vec3<f32> {
  let size = vec2<i32>(textureDimensions(tex, level));
  let maxCoord = size - vec2<i32>(1, 1);
  let p = uv * vec2<f32>(size) - 0.5;
  let lo = vec2<i32>(floor(p));
  let f = fract(p);
  let a = vec3<f32>(textureLoad(tex, clamp(lo, vec2<i32>(0, 0), maxCoord), level).rgb);
  let b = vec3<f32>(textureLoad(tex, clamp(lo + vec2<i32>(1, 0), vec2<i32>(0, 0), maxCoord), level).rgb);
  let c = vec3<f32>(textureLoad(tex, clamp(lo + vec2<i32>(0, 1), vec2<i32>(0, 0), maxCoord), level).rgb);
  let d = vec3<f32>(textureLoad(tex, clamp(lo + vec2<i32>(1, 1), vec2<i32>(0, 0), maxCoord), level).rgb);
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y) / 65535.0;
}

fn sample16(tex: texture_2d<u32>, uv: vec2<f32>, lod: f32) -> vec3<f32> {
  let level = i32(floor(lod));
  let base = sample16Level(tex, uv, level);
  let blend = fract(lod);
  if (blend == 0.0) { return base; }
  return mix(base, sample16Level(tex, uv, level + 1), blend);
}

fn mipLod(dx: vec2<f32>, dy: vec2<f32>, size: vec2<u32>, levels: u32, offscreen: bool) -> f32 {
  if (offscreen || levels == 1) { return 0.0; }
  let scale = vec2<f32>(size);
  return clamp(log2(max(1.0, max(length(dx * scale), length(dy * scale)))), 0.0, f32(levels - 1));
}

fn geometryMap(uv: vec2<f32>) -> vec2<f32> {
  if (u.u10.z < 0.5) { return uv; }
  var q = uv;
  let flips = i32(round(u.u10.y));
  if ((flips & 1) != 0) { q.x = 1.0 - q.x; }
  if ((flips & 2) != 0) { q.y = 1.0 - q.y; }
  let turns = i32(round(u.u10.x));
  if (turns == 1) { q = vec2<f32>(q.y, 1.0 - q.x); }
  else if (turns == 2) { q = vec2<f32>(1.0 - q.x, 1.0 - q.y); }
  else if (turns == 3) { q = vec2<f32>(1.0 - q.y, q.x); }
  let px = (q.x - 0.5) * 2.0 * u.u8.z;
  let py = (q.y - 0.5) * 2.0 * u.u8.w * u.u9.w;
  let rx = px * u.u9.x - py * u.u9.y;
  let ry = px * u.u9.y + py * u.u9.x;
  return vec2<f32>(u.u8.x + rx, u.u8.y + ry * u.u9.z);
}

fn insideCrop(suv: vec2<f32>) -> bool {
  let dx = suv.x - u.u11.x;
  let dy = (suv.y - u.u11.y) * u.u9.w;
  let lx =  dx * u.u12.x + dy * u.u12.y;
  let ly = -dx * u.u12.y + dy * u.u12.x;
  return abs(lx) <= u.u11.z && abs(ly) <= u.u11.w * u.u9.w;
}

fn luma(c: vec3<f32>) -> f32 {
  return dot(c, vec3<f32>(0.2126, 0.7152, 0.0722));
}

fn tonePosition(l: f32, m0: f32) -> f32 {
  var m = clamp(m0, 0.0, 1.0);
  if (m <= 0.0 || m >= 1.0) { m = 0.5; }
  if (l <= m) { return 0.5 * l / m; }
  return 0.5 + 0.5 * (l - m) / (1.0 - m);
}

fn curve(x: f32, row: i32) -> f32 {
  let maxIdx = f32(${CURVE_TABLE_SIZE} - 1);
  let pos = clamp(x, 0.0, 1.0) * maxIdx;
  let i0 = i32(floor(pos));
  let i1 = min(i0 + 1, ${CURVE_TABLE_SIZE} - 1);
  let t = pos - f32(i0);
  let v0 = textureLoad(uCurves, vec2<i32>(i0, row), 0).r;
  let v1 = textureLoad(uCurves, vec2<i32>(i1, row), 0).r;
  return mix(v0, v1, t);
}

fn layer2(c0: vec3<f32>, suv: vec2<f32>) -> vec3<f32> {
  if (u.u12.z < 0.5) { return c0; }
  var c = c0 * u.u13.xyz;
  let lExposure = u.u13.w;
  let lContrast = u.u14.x;
  let lBrightness = u.u14.y;
  let lSaturation = u.u14.z;
  let lHighlights = u.u14.w;
  let lShadows = u.u15.x;
  let lBlack = u.u15.y;
  let lWhite = u.u15.z;
  let lVigAmt = u.u15.w;
  let lVigMid = u.u16.x;
  let lMidGrey = u.u10.w;

  if (lExposure != 1.0) {
    c = pow(pow(max(c, vec3<f32>(0.0)), vec3<f32>(2.2)) * lExposure, vec3<f32>(1.0 / 2.2));
  }
  if (lContrast != 0.0) {
    let k = 1.0 + lContrast * 1.2;
    c = (c - lMidGrey) * k + lMidGrey;
  }
  if (lBrightness != 0.0) {
    c = pow(max(c, vec3<f32>(0.0)), vec3<f32>(1.0 / (1.0 + lBrightness * 0.8)));
  }
  var l = tonePosition(luma(c), lMidGrey);
  if (lShadows != 0.0) {
    let w = (1.0 - l) * (1.0 - l);
    c += lShadows * 0.25 * w * (1.0 - c);
  }
  if (lHighlights != 0.0) {
    let w = l * l;
    let factor = select(c, 1.0 - c, lHighlights > 0.0);
    c += lHighlights * 0.25 * w * factor;
  }
  c = (c - lBlack) / max(1.0 - lBlack - lWhite, 0.05);
  l = luma(c);
  c = vec3<f32>(l) + (c - vec3<f32>(l)) * lSaturation;
  let ls = clamp(tonePosition(l, lMidGrey), 0.0, 1.0);
  let wS = (1.0 - ls) * (1.0 - ls);
  let wH = ls * ls;
  let wM = max(1.0 - wS - wH, 0.0);
  c += u.u16.yzw + u.u17.xyz * wS + u.u18.xyz * wM + u.u19.xyz * wH;
  c *= 1.0 + u.u20.x + u.u20.y * wS + u.u20.z * wM + u.u20.w * wH;
  if (u.u12.w > 0.5) {
    c = clamp(c, vec3<f32>(0.0), vec3<f32>(1.0));
    let ly = luma(c);
    let ly2 = curve(ly, 1);
    c *= select(1.0, ly2 / ly, ly > 1e-4);
    c = clamp(c, vec3<f32>(0.0), vec3<f32>(1.0));
    c = vec3<f32>(curve(c.r, 0), curve(c.g, 0), curve(c.b, 0));
    c = vec3<f32>(curve(c.r, 2), curve(c.g, 3), curve(c.b, 4));
  }
  if (lVigAmt != 0.0) {
    let p = suv - 0.5;
    let d = length(p * 2.0);
    let fall = smoothstep(lVigMid * 1.2, 1.5, d);
    c *= 1.0 + lVigAmt * fall * 0.9;
  }
  return clamp(c, vec3<f32>(0.0), vec3<f32>(1.0));
}

fn displayConvert(c: vec3<f32>, sourceSpace: f32) -> vec3<f32> {
  let outSpace = u.u3.w;
  if (abs(sourceSpace - outSpace) < 0.5) { return c; }
  let low = c / 12.92;
  let high = pow((max(c, vec3<f32>(0.0)) + 0.055) / 1.055, vec3<f32>(2.4));
  var lin = select(low, high, c > vec3<f32>(0.04045));
  let p3ToSrgb = mat3x3<f32>(
    vec3<f32>(1.2249401763, -0.0420569547, -0.0196375546),
    vec3<f32>(-0.2249401763, 1.0420569547, -0.0786360456),
    vec3<f32>(0.0, 0.0, 1.0982736001)
  );
  let srgbToP3 = mat3x3<f32>(
    vec3<f32>(0.8224619687, 0.0331941988, 0.0170826307),
    vec3<f32>(0.1775380313, 0.9668058012, 0.0723974407),
    vec3<f32>(0.0, 0.0, 0.9105199286)
  );
  lin = select(srgbToP3 * lin, p3ToSrgb * lin, sourceSpace > 0.5);
  if (u.u4.w > 0.5) {
    lin = max(lin, vec3<f32>(0.0));
  } else {
    lin = clamp(lin, vec3<f32>(0.0), vec3<f32>(1.0));
  }
  let encLow = 12.92 * lin;
  let encHigh = 1.055 * pow(lin, vec3<f32>(1.0 / 2.4)) - 0.055;
  return select(encLow, encHigh, lin > vec3<f32>(0.0031308));
}

@fragment
fn fs_main(in: VsOut) -> @location(0) vec4<f32> {
  var ouv: vec2<f32>;
  let offscreen = u.u1.z > 0.5;
  if (offscreen) {
    ouv = in.uv;
  } else {
    let px = in.uv * u.u0.xy;
    ouv = (px - u.u0.zw) / u.u1.xy;
  }
  let suv = geometryMap(ouv);
  let imgMap = mat3x3<f32>(u.u5.xyz, u.u6.xyz, u.u7.xyz);
  let imageUv = (imgMap * vec3<f32>(suv, 1.0)).xy;
  let sourceDx = dpdx(suv);
  let sourceDy = dpdy(suv);
  let imageDx = dpdx(imageUv);
  let imageDy = dpdy(imageUv);
  if ((!offscreen && (any(ouv < vec2<f32>(0.0)) || any(ouv > vec2<f32>(1.0))))
      || any(suv < vec2<f32>(0.0)) || any(suv > vec2<f32>(1.0))) {
    return vec4<f32>(vec3<f32>(u.u1.w), 1.0);
  }

  let cmpMode = i32(round(u.u4.x));
  let before = cmpMode == 2 || (cmpMode == 1 && ouv.x < u.u4.y);
  var c: vec3<f32>;
  if (before && u.u2.y > 0.5) {
    if (u.u2.w > 0.5) {
      let lod = mipLod(sourceDx, sourceDy, textureDimensions(uOriginal16), textureNumLevels(uOriginal16), offscreen);
      c = sample16(uOriginal16, suv, lod);
    } else {
      let lod = mipLod(sourceDx, sourceDy, textureDimensions(uOriginal), textureNumLevels(uOriginal), offscreen);
      c = textureSampleLevel(uOriginal, uLinearSampler, suv, lod).rgb;
    }
    c = displayConvert(c, u.u3.z);
  } else if (u.u2.x > 0.5) {
    if (any(imageUv < vec2<f32>(0.0)) || any(imageUv > vec2<f32>(1.0))) {
      return vec4<f32>(vec3<f32>(u.u1.w), 1.0);
    }
    var sampled: vec3<f32>;
    if (u.u2.z > 0.5) {
      let lod = mipLod(imageDx, imageDy, textureDimensions(uImage16), textureNumLevels(uImage16), offscreen);
      sampled = sample16(uImage16, imageUv, lod);
      if (u.u6.w > 0.5) { sampled *= 2.0; }
    } else {
      let lod = mipLod(imageDx, imageDy, textureDimensions(uImage), textureNumLevels(uImage), offscreen);
      sampled = textureSampleLevel(uImage, uLinearSampler, imageUv, lod).rgb;
    }
    if (u.u3.x < 0.5) {
      sampled = layer2(sampled, suv);
    }
    c = displayConvert(sampled, u.u3.y);
  } else {
    c = vec3<f32>(u.u1.w);
  }

  if (u.u5.w > 0.5 && (u.u2.x > 0.5 || (before && u.u2.y > 0.5))) {
    // Match the half-code tolerance to the sampled texture. Extended
    // swapchains can still be showing ordinary SDR or original frames.
    let extendedDraft = u.u6.w > 0.5;
    let halfCode = select(0.5, 1.0, extendedDraft) / 65535.0;
    let ceiling = select(1.0, 2.0 * ${HDR_PREVIEW_MAX_CODE}.0 / 65535.0, extendedDraft);
    let high = any(c >= vec3<f32>(ceiling - halfCode));
    let low = any(c <= vec3<f32>(halfCode));
    if (high && low) { c = vec3<f32>(0.93, 0.22, 0.86); }
    else if (high) { c = vec3<f32>(1.0, 0.24, 0.16); }
    else if (low) { c = vec3<f32>(0.12, 0.45, 1.0); }
  }

  if (u.u4.z > 0.5 && !insideCrop(suv)) {
    c *= 0.4;
  }
  return vec4<f32>(c, 1.0);
}
`;

export interface UniformMeta {
  offscreen: boolean;
  hasImage: boolean;
  hasOriginal: boolean;
  imageWide: boolean;
  originalWide: boolean;
  imageProcessed: boolean;
  imageMap: Float32Array;
  imageSpace: DisplaySpace;
  originalSpace: DisplaySpace;
  outputSpace: DisplaySpace;
  hdrExtended: boolean;
}

export function packUniforms(s: DrawState, meta: UniformMeta): Float32Array {
  const f = new Float32Array(UNIFORM_FLOATS);
  const g = uniform(s.display, s.sourceSize);
  const crop = s.editingCrop ? uniform(s.editingCrop, s.sourceSize) : uniform(GEOMETRY_DEFAULT, s.sourceSize);
  const l = layer2Uniforms(s.adjustments, SRGB_MID_GREY);
  const effectiveCompare = meta.offscreen && s.compare !== 2 ? 0 : s.compare;

  // u0: viewport.xy, offset.xy
  f[0] = s.viewport.width;
  f[1] = s.viewport.height;
  f[2] = s.offset.x;
  f[3] = s.offset.y;

  // u1: outSize.xy, offscreen, surround
  f[4] = s.outSize.width;
  f[5] = s.outSize.height;
  f[6] = meta.offscreen ? 1 : 0;
  f[7] = s.surround;

  // u2: hasImage, hasOriginal, imageWide, originalWide
  f[8] = meta.hasImage ? 1 : 0;
  f[9] = meta.hasOriginal ? 1 : 0;
  f[10] = meta.imageWide ? 1 : 0;
  f[11] = meta.originalWide ? 1 : 0;

  // u3: imageProcessed, imageSpace, originalSpace, outputSpace
  f[12] = meta.imageProcessed ? 1 : 0;
  f[13] = meta.imageSpace === 'display-p3' ? 1 : 0;
  f[14] = meta.originalSpace === 'display-p3' ? 1 : 0;
  f[15] = meta.outputSpace === 'display-p3' ? 1 : 0;

  // u4: compare, split, editingCrop, hdrExtended
  f[16] = effectiveCompare;
  f[17] = s.split;
  f[18] = s.editingCrop && !meta.offscreen ? 1 : 0;
  f[19] = meta.hdrExtended ? 1 : 0;

  // u5..u7: imageMap columns 0..2, and the display-only clipping flag in u5.w.
  f[20] = meta.imageMap[0] ?? 1; f[21] = meta.imageMap[1] ?? 0; f[22] = meta.imageMap[2] ?? 0;
  f[23] = s.clippingWarnings && !meta.offscreen ? 1 : 0;
  f[24] = meta.imageMap[3] ?? 0; f[25] = meta.imageMap[4] ?? 1; f[26] = meta.imageMap[5] ?? 0;
  f[28] = meta.imageMap[6] ?? 0; f[29] = meta.imageMap[7] ?? 0; f[30] = meta.imageMap[8] ?? 1;

  // u8..u10: display geometry + lMidGrey
  f[32] = g.centre[0]; f[33] = g.centre[1]; f[34] = g.halfExtent[0]; f[35] = g.halfExtent[1];
  f[36] = g.cosSin[0]; f[37] = g.cosSin[1]; f[38] = g.pixelRatio[0]; f[39] = g.pixelRatio[1];
  f[40] = g.quarterTurns; f[41] = g.flips; f[42] = g.active ? 1 : 0; f[43] = l.midGrey;

  // u11..u12: crop geometry + lEnabled + lCurves
  f[44] = crop.centre[0]; f[45] = crop.centre[1]; f[46] = crop.halfExtent[0]; f[47] = crop.halfExtent[1];
  f[48] = crop.cosSin[0]; f[49] = crop.cosSin[1]; f[50] = l.enabled ? 1 : 0; f[51] = l.curvesActive ? 1 : 0;

  // u13..u20: layer2 uniforms
  f[52] = l.wbGain[0]; f[53] = l.wbGain[1]; f[54] = l.wbGain[2]; f[55] = l.exposureGain;
  f[56] = l.contrast; f[57] = l.brightness; f[58] = l.saturation; f[59] = l.highlights;
  f[60] = l.shadows; f[61] = l.blackPoint; f[62] = l.whitePoint; f[63] = l.vignetteAmount;
  f[64] = l.vignetteMidpoint; f[65] = l.cbMaster[0]; f[66] = l.cbMaster[1]; f[67] = l.cbMaster[2];
  f[68] = l.cbShadows[0]; f[69] = l.cbShadows[1]; f[70] = l.cbShadows[2];
  f[72] = l.cbMidtones[0]; f[73] = l.cbMidtones[1]; f[74] = l.cbMidtones[2];
  f[76] = l.cbHighlights[0]; f[77] = l.cbHighlights[1]; f[78] = l.cbHighlights[2];
  f[80] = l.cbLum[0]; f[81] = l.cbLum[1]; f[82] = l.cbLum[2]; f[83] = l.cbLum[3];

  return f;
}

const GPU_SHADER_STAGE_VERTEX = 0x1;
const GPU_SHADER_STAGE_FRAGMENT = 0x2;
const GPU_SHADER_STAGE_COMPUTE = 0x4;

export class WebGPURenderer implements CanvasRenderer {
  readonly backend = 'webgpu' as const;
  readonly maxTexture: number;
  displaySpace: DisplaySpace = 'srgb';
  displayPrecision: 'float16' | 'unorm8' = 'unorm8';
  hdrMode: 'extended' | 'standard' = 'standard';

  private device: GpuDeviceLike;
  private ctx: GpuCanvasContextLike;
  private preferredFormat: string;
  private canvasFormat = 'rgba16float';
  private p3Supported = false;
  private hdrRequested = false;
  private shaderModule: GpuShaderModuleLike;
  private bindGroupLayout: GpuBindGroupLayoutLike;
  private pipelineLayout: GpuPipelineLayoutLike;
  private canvasPipeline: GpuRenderPipelineLike;
  private offscreenPipeline: GpuRenderPipelineLike;
  private uniformBuffer: GpuBufferLike;
  private sampler: GpuSamplerLike;

  private dummyRgba8: GpuTextureLike;
  private dummyRgba16: GpuTextureLike;
  private imageTex: GpuTextureLike | null = null;
  private image16Tex: GpuTextureLike | null = null;
  private originalTex: GpuTextureLike | null = null;
  private original16Tex: GpuTextureLike | null = null;
  private curvesTex: GpuTextureLike;

  private bindGroup: GpuBindGroupLike | null = null;
  private draftBindGroup: { texture: GpuTextureLike; original: GpuTextureLike | null; bindings: GpuBindGroupLike } | null = null;
  private offscreenTex: GpuTextureLike | null = null;
  private offscreenSize = { width: 0, height: 0 };
  private stagingBuffer: GpuBufferLike | null = null;
  private stagingBytes = 0;
  private histBindGroupLayout: GpuBindGroupLayoutLike | null = null;
  private histPipeline: GpuComputePipelineLike | null = null;
  private histStorageBuffer: GpuBufferLike | null = null;
  private histReadbackBuffer: GpuBufferLike | null = null;
  private histBindGroup: GpuBindGroupLike | null = null;
  private histUnsupported = false;
  private readbackChain: Promise<void> = Promise.resolve();

  private hasImage = false;
  private hasOriginal = false;
  private imageWide = false;
  private originalWide = false;
  private imageInfo: Pick<DisplayImage, 'colorSpace' | 'processedGeometry'> | null = null;
  private originalSpace: DisplaySpace = 'srgb';
  private curvesKey = '';
  private destroyed = false;
  private deviceLost = false;

  private constructor(
    device: GpuDeviceLike,
    ctx: GpuCanvasContextLike,
    preferredFormat: string,
    shaderModule: GpuShaderModuleLike,
    bindGroupLayout: GpuBindGroupLayoutLike,
    pipelineLayout: GpuPipelineLayoutLike,
    offscreenPipeline: GpuRenderPipelineLike,
    onLost?: (reason: string) => void,
  ) {
    this.device = device;
    this.ctx = ctx;
    this.preferredFormat = preferredFormat;
    this.maxTexture = Math.max(4096, device.limits?.maxTextureDimension2D ?? 8192);
    this.shaderModule = shaderModule;
    this.bindGroupLayout = bindGroupLayout;
    this.pipelineLayout = pipelineLayout;
    this.offscreenPipeline = offscreenPipeline;
    if (device.lost && typeof device.lost.then === 'function') {
      void device.lost.then((info) => {
        if (this.destroyed) return;
        this.deviceLost = true;
        this.bindGroup = null;
        this.imageTex = null;
        this.image16Tex = null;
        this.originalTex = null;
        this.original16Tex = null;
        const msg = info?.message || info?.reason || 'WebGPU device lost';
        onLost?.(msg);
      });
    }

    this.uniformBuffer = device.createBuffer({
      size: UNIFORM_FLOATS * 4,
      usage: GPU_BUFFER_USAGE.UNIFORM | GPU_BUFFER_USAGE.COPY_DST,
    });
    this.sampler = device.createSampler({
      magFilter: 'linear',
      minFilter: 'linear',
      mipmapFilter: 'linear',
      addressModeU: 'clamp-to-edge',
      addressModeV: 'clamp-to-edge',
    });

    this.dummyRgba8 = device.createTexture({
      size: { width: 1, height: 1, depthOrArrayLayers: 1 },
      format: 'rgba8unorm',
      usage: GPU_TEXTURE_USAGE.TEXTURE_BINDING | GPU_TEXTURE_USAGE.COPY_DST,
    });
    device.queue.writeTexture(
      { texture: this.dummyRgba8 },
      new Uint8Array([0, 0, 0, 255]),
      { bytesPerRow: 4, rowsPerImage: 1 },
      { width: 1, height: 1, depthOrArrayLayers: 1 },
    );

    this.dummyRgba16 = device.createTexture({
      size: { width: 1, height: 1, depthOrArrayLayers: 1 },
      format: 'rgba16uint',
      usage: GPU_TEXTURE_USAGE.TEXTURE_BINDING | GPU_TEXTURE_USAGE.COPY_DST,
    });
    device.queue.writeTexture(
      { texture: this.dummyRgba16 },
      new Uint16Array([0, 0, 0, 65535]),
      { bytesPerRow: 8, rowsPerImage: 1 },
      { width: 1, height: 1, depthOrArrayLayers: 1 },
    );

    this.curvesTex = device.createTexture({
      size: { width: CURVE_TABLE_SIZE, height: 5, depthOrArrayLayers: 1 },
      format: 'r32float',
      usage: GPU_TEXTURE_USAGE.TEXTURE_BINDING | GPU_TEXTURE_USAGE.COPY_DST,
    });
    device.queue.writeTexture(
      { texture: this.curvesTex },
      new Float32Array(CURVE_TABLE_SIZE * 5),
      { bytesPerRow: CURVE_TABLE_SIZE * 4, rowsPerImage: 5 },
      { width: CURVE_TABLE_SIZE, height: 5, depthOrArrayLayers: 1 },
    );

    // Probe P3 support once cleanly before settling initial swapchain configuration.
    this.p3Supported = this.probeDisplayP3();
    this.configureSwapchain();
    this.canvasPipeline = this.makePipeline(this.canvasFormat);
  }

  static async create(
    canvas: HTMLCanvasElement,
    gpuOverride?: GpuNavigatorLike,
    onLost?: (reason: string) => void,
  ): Promise<WebGPURenderer | null> {
    if (!gpuOverride && (globalThis as { __SPK_DISABLE_WEBGPU__?: boolean }).__SPK_DISABLE_WEBGPU__) {
      return null;
    }
    const nav = gpuOverride ?? (typeof navigator !== 'undefined'
      ? (navigator as Navigator & { gpu?: GpuNavigatorLike }).gpu
      : undefined);
    if (!nav) return null;

    const adapter = await nav.requestAdapter({ powerPreference: 'high-performance' });
    if (!adapter) return null;

    const device = await adapter.requestDevice();
    const preferredFormat = nav.getPreferredCanvasFormat() || 'bgra8unorm';
    let shaderModule: GpuShaderModuleLike;
    let bindGroupLayout: GpuBindGroupLayoutLike;
    let pipelineLayout: GpuPipelineLayoutLike;
    let offscreenPipeline: GpuRenderPipelineLike;
    try {
      shaderModule = device.createShaderModule({ code: WGSL_SHADER });
      bindGroupLayout = device.createBindGroupLayout({
        entries: [
          { binding: 0, visibility: GPU_SHADER_STAGE_VERTEX | GPU_SHADER_STAGE_FRAGMENT, buffer: { type: 'uniform' } },
          { binding: 1, visibility: GPU_SHADER_STAGE_FRAGMENT, sampler: { type: 'filtering' } },
          { binding: 2, visibility: GPU_SHADER_STAGE_FRAGMENT, texture: { sampleType: 'float' } },
          { binding: 3, visibility: GPU_SHADER_STAGE_FRAGMENT, texture: { sampleType: 'float' } },
          { binding: 4, visibility: GPU_SHADER_STAGE_FRAGMENT, texture: { sampleType: 'uint' } },
          { binding: 5, visibility: GPU_SHADER_STAGE_FRAGMENT, texture: { sampleType: 'uint' } },
          { binding: 6, visibility: GPU_SHADER_STAGE_FRAGMENT, texture: { sampleType: 'unfilterable-float' } },
        ],
      });
      pipelineLayout = device.createPipelineLayout({ bindGroupLayouts: [bindGroupLayout] });
      offscreenPipeline = device.createRenderPipeline({
        layout: pipelineLayout,
        vertex: { module: shaderModule, entryPoint: 'vs_main' },
        fragment: {
          module: shaderModule,
          entryPoint: 'fs_main',
          targets: [{ format: 'rgba8unorm' }],
        },
        primitive: { topology: 'triangle-list' },
      });
      // Validate preferred presentation pipeline compilation BEFORE calling
      // canvas.getContext('webgpu') so a shader/driver failure never locks the
      // canvas element away from falling back to WebGL2.
      device.createRenderPipeline({
        layout: pipelineLayout,
        vertex: { module: shaderModule, entryPoint: 'vs_main' },
        fragment: {
          module: shaderModule,
          entryPoint: 'fs_main',
          targets: [{ format: preferredFormat }],
        },
        primitive: { topology: 'triangle-list' },
      });
    } catch (e) {
      device.destroy();
      throw e;
    }

    const ctx = canvas.getContext('webgpu') as GpuCanvasContextLike | null;
    if (!ctx) {
      device.destroy();
      return null;
    }

    return new WebGPURenderer(
      device,
      ctx,
      preferredFormat,
      shaderModule,
      bindGroupLayout,
      pipelineLayout,
      offscreenPipeline,
      onLost,
    );
  }

  private makePipeline(format: string): GpuRenderPipelineLike {
    return this.device.createRenderPipeline({
      layout: this.pipelineLayout,
      vertex: { module: this.shaderModule, entryPoint: 'vs_main' },
      fragment: {
        module: this.shaderModule,
        entryPoint: 'fs_main',
        targets: [{ format }],
      },
      primitive: { topology: 'triangle-list' },
    });
  }

  private configureCanvas(config: GpuCanvasConfigurationLike): void {
    this.ctx.configure(config);
    // A successful configure() can still leave the canvas in standard mode.
    // Read once per configuration, never in the draw loop.
    const extended = config.toneMapping?.mode === 'extended';
    const p3 = config.colorSpace === 'display-p3';
    if (!this.ctx.getConfiguration && !extended) return;

    let actual: GpuCanvasConfigurationLike | null | undefined;
    try {
      actual = this.ctx.getConfiguration?.();
    } catch (error) {
      // Keep the legacy sRGB SDR path usable when readback is unavailable.
      if (p3 || extended) throw error;
      return;
    }
    if (actual && actual.format !== config.format) {
      throw new Error('WebGPU canvas did not apply the requested texture format');
    }
    if (p3 && actual?.colorSpace !== 'display-p3') {
      throw new Error('WebGPU canvas did not apply Display P3');
    }
    if (extended && actual?.toneMapping?.mode !== 'extended') {
      throw new Error('WebGPU canvas did not apply extended tone mapping');
    }
  }

  private probeDisplayP3(): boolean {
    for (const fmt of ['rgba16float', this.preferredFormat]) {
      try {
        this.configureCanvas({
          device: this.device,
          format: fmt,
          colorSpace: 'display-p3',
          alphaMode: 'opaque',
          usage: GPU_TEXTURE_USAGE.RENDER_ATTACHMENT,
        });
        return true;
      } catch {
        // Try next format or fall back to sRGB.
      }
    }
    return false;
  }

  private configureSwapchain(): void {
    const colorSpace: DisplaySpace = this.p3Supported && this.displaySpace === 'display-p3' ? 'display-p3' : 'srgb';
    const wantTone: 'extended' | 'standard' = this.hdrRequested ? 'extended' : 'standard';

    const baseFloat: GpuCanvasConfigurationLike = {
      device: this.device,
      format: 'rgba16float',
      colorSpace,
      alphaMode: 'opaque',
      usage: GPU_TEXTURE_USAGE.RENDER_ATTACHMENT,
    };

    try {
      this.configureCanvas({ ...baseFloat, toneMapping: { mode: wantTone } });
      this.canvasFormat = 'rgba16float';
      this.displayPrecision = 'float16';
      this.hdrMode = wantTone;
      this.displaySpace = colorSpace;
      return;
    } catch {
      // Retry rgba16float without toneMapping (older runtimes).
    }

    try {
      this.configureCanvas(baseFloat);
      this.canvasFormat = 'rgba16float';
      this.displayPrecision = 'float16';
      this.hdrMode = 'standard';
      this.displaySpace = colorSpace;
      return;
    } catch {
      // Fall back to preferred 8-bit/BGRA format.
    }

    try {
      this.configureCanvas({
        device: this.device,
        format: this.preferredFormat,
        colorSpace,
        alphaMode: 'opaque',
        usage: GPU_TEXTURE_USAGE.RENDER_ATTACHMENT,
      });
      this.canvasFormat = this.preferredFormat;
      this.displayPrecision = 'unorm8';
      this.hdrMode = 'standard';
      this.displaySpace = colorSpace;
      return;
    } catch {
      // Final safe configuration: sRGB on preferred format.
    }

    this.configureCanvas({
      device: this.device,
      format: this.preferredFormat,
      colorSpace: 'srgb',
      alphaMode: 'opaque',
      usage: GPU_TEXTURE_USAGE.RENDER_ATTACHMENT,
    });
    this.canvasFormat = this.preferredFormat;
    this.displayPrecision = 'unorm8';
    this.hdrMode = 'standard';
    this.displaySpace = 'srgb';
  }

  supportsP3(): boolean {
    return this.p3Supported;
  }

  setDisplaySpace(space: DisplaySpace): DisplaySpace {
    const target: DisplaySpace = this.p3Supported && space === 'display-p3' ? 'display-p3' : 'srgb';
    if (this.destroyed || this.displaySpace === target) return this.displaySpace;
    const prevFmt = this.canvasFormat;
    this.displaySpace = target;
    this.configureSwapchain();
    if (this.canvasFormat !== prevFmt) {
      this.canvasPipeline = this.makePipeline(this.canvasFormat);
    }
    return this.displaySpace;
  }

  setHdr(enabled: boolean): void {
    if (this.destroyed || this.hdrRequested === enabled) return;
    const prevFmt = this.canvasFormat;
    this.hdrRequested = enabled;
    this.configureSwapchain();
    if (this.canvasFormat !== prevFmt) {
      this.canvasPipeline = this.makePipeline(this.canvasFormat);
    }
  }

  private readonly imageMipmaps = new WeakMap<GpuTextureLike, WebGPUMipmaps>();

  private uploadImagePair(
    img: DisplayImage | null,
    old8: GpuTextureLike | null,
    old16: GpuTextureLike | null,
  ): { ok: boolean; wide: boolean; tex8: GpuTextureLike | null; tex16: GpuTextureLike | null } {
    if (!img) {
      if (old8 || old16) {
        old8?.destroy();
        old16?.destroy();
        this.bindGroup = null;
      }
      return { ok: false, wide: false, tex8: null, tex16: null };
    }
    const wide = img.format === 'rgba16';
    const expectedBytes = img.width * img.height * (wide ? 8 : 4);
    if (
      img.width <= 0
      || img.height <= 0
      || img.width > this.maxTexture
      || img.height > this.maxTexture
      || img.data.byteLength !== expectedBytes
    ) {
      if (old8 || old16) {
        old8?.destroy();
        old16?.destroy();
        this.bindGroup = null;
      }
      return { ok: false, wide, tex8: null, tex16: null };
    }
    const reusable = wide ? old16 : old8;
    const staleOther = wide ? old8 : old16;
    let tex: GpuTextureLike;
    if (reusable && reusable.width === img.width && reusable.height === img.height) {
      tex = reusable;
      if (staleOther) {
        staleOther.destroy();
        this.bindGroup = null;
      }
    } else {
      old8?.destroy();
      old16?.destroy();
      this.bindGroup = null;
      const format = wide ? 'rgba16uint' : 'rgba8unorm';
      const levels = this.device.createComputePipeline ? mipLevelCount(img.width, img.height) : 1;
      tex = this.device.createTexture({
        size: { width: img.width, height: img.height, depthOrArrayLayers: 1 },
        format,
        mipLevelCount: levels,
        usage: GPU_TEXTURE_USAGE.TEXTURE_BINDING | GPU_TEXTURE_USAGE.COPY_DST
          | (levels > 1 ? GPU_TEXTURE_USAGE.STORAGE_BINDING : 0),
      });
      if (levels > 1) this.imageMipmaps.set(tex, new WebGPUMipmaps(this.device, tex, format, levels));
    }
    const payload = img.data.byteOffset % 2 === 0
      ? img.data
      : img.data.slice();
    this.device.queue.writeTexture(
      { texture: tex },
      payload,
      { offset: 0, bytesPerRow: img.width * (wide ? 8 : 4), rowsPerImage: img.height },
      { width: img.width, height: img.height, depthOrArrayLayers: 1 },
    );
    const mipmaps = this.imageMipmaps.get(tex);
    if (mipmaps) {
      const encoder = this.device.createCommandEncoder();
      mipmaps.encode(encoder);
      this.device.queue.submit([encoder.finish()]);
    }
    return {
      ok: true,
      wide,
      tex8: wide ? null : tex,
      tex16: wide ? tex : null,
    };
  }

  setImage(img: DisplayImage | null): void {
    if (this.destroyed || this.deviceLost) return;
    const res = this.uploadImagePair(img, this.imageTex, this.image16Tex);
    this.imageTex = res.tex8;
    this.image16Tex = res.tex16;
    this.hasImage = res.ok;
    this.imageWide = res.wide;
    this.imageInfo = img;
  }

  setOriginal(img: DisplayImage | null): void {
    if (this.destroyed || this.deviceLost) return;
    const res = this.uploadImagePair(img, this.originalTex, this.original16Tex);
    this.originalTex = res.tex8;
    this.original16Tex = res.tex16;
    this.hasOriginal = res.ok;
    this.originalWide = res.wide;
    this.originalSpace = previewSpace(img?.colorSpace);
  }

  private setCurves(a: Adjustments): void {
    const key = JSON.stringify(a.curves);
    if (key === this.curvesKey) return;
    this.curvesKey = key;
    this.device.queue.writeTexture(
      { texture: this.curvesTex },
      curveTables(a.curves),
      { bytesPerRow: CURVE_TABLE_SIZE * 4, rowsPerImage: 5 },
      { width: CURVE_TABLE_SIZE, height: 5, depthOrArrayLayers: 1 },
    );
  }

  private imageBindGroup(image16: GpuTextureLike | null): GpuBindGroupLike {
    return this.device.createBindGroup({
      layout: this.bindGroupLayout,
      entries: [
        { binding: 0, resource: { buffer: this.uniformBuffer } },
        { binding: 1, resource: this.sampler },
        { binding: 2, resource: (this.imageTex ?? this.dummyRgba8).createView() },
        { binding: 3, resource: (this.originalTex ?? this.dummyRgba8).createView() },
        { binding: 4, resource: (image16 ?? this.dummyRgba16).createView() },
        { binding: 5, resource: (this.original16Tex ?? this.dummyRgba16).createView() },
        { binding: 6, resource: this.curvesTex.createView() },
      ],
    });
  }

  private ensureBindGroup(): GpuBindGroupLike {
    return this.bindGroup ??= this.imageBindGroup(this.image16Tex);
  }

  clear(_width: number, _height: number, surround: number): void {
    if (this.destroyed || this.deviceLost) return;
    const target = this.ctx.getCurrentTexture();
    const enc = this.device.createCommandEncoder();
    const pass = enc.beginRenderPass({
      colorAttachments: [{
        view: target.createView(),
        loadOp: 'clear',
        storeOp: 'store',
        clearValue: { r: surround, g: surround, b: surround, a: 1 },
      }],
    });
    pass.end();
    this.device.queue.submit([enc.finish()]);
  }

  private writeStateUniforms(s: DrawState, offscreen: boolean,
                             draft?: Pick<DisplayImage, 'colorSpace' | 'processedGeometry'> & { extended: boolean }): void {
    if (!draft) this.setCurves(s.adjustments);
    const info = draft ?? this.imageInfo;
    const data = packUniforms(s, {
      offscreen,
      hasImage: !!draft || this.hasImage,
      hasOriginal: this.hasOriginal,
      imageWide: !!draft || this.imageWide,
      originalWide: this.originalWide,
      imageProcessed: !!info?.processedGeometry,
      imageMap: processedImageMap(info?.processedGeometry, s.sourceSize),
      imageSpace: previewSpace(info?.colorSpace),
      originalSpace: this.originalSpace,
      outputSpace: this.displaySpace,
      hdrExtended: !offscreen && this.displayPrecision === 'float16' && this.hdrMode === 'extended',
    });
    // Only the resident draft uses half-range codes. Originals, host
    // frames and offscreen output always keep their ordinary UNORM scale.
    data[27] = draft?.extended ? 1 : 0;
    this.device.queue.writeBuffer(this.uniformBuffer, 0, data);
  }

  draw(s: DrawState): boolean {
    if (this.destroyed || this.deviceLost) return false;
    this.writeStateUniforms(s, false);
    const enc = this.device.createCommandEncoder();
    this.encodeCanvas(enc, s, this.ensureBindGroup());
    this.device.queue.submit([enc.finish()]);
    return s.compare === 2 ? this.hasOriginal : this.hasImage;
  }

  private canDisplayExtended(space: DisplaySpace): boolean {
    return this.hdrMode === 'extended' && this.displayPrecision === 'float16' && this.displaySpace === space;
  }

  async prepareLinearPreview(input: LinearPreviewInput, table?: PackLut, requestHdr = false): Promise<LinearPreview> {
    if (this.destroyed || this.deviceLost) throw new Error('WebGPU device is unavailable');
    const draft = await LinearPreview.create(this.device, input, table, requestHdr && this.canDisplayExtended(input.target.display));
    if (this.destroyed || this.deviceLost) {
      draft.destroy();
      throw new Error('WebGPU device is unavailable');
    }
    return draft;
  }

  drawLinearPreview(s: DrawState, draft: LinearPreview, grade: Adjustments,
                    geometry: NonNullable<DisplayImage['processedGeometry']>): boolean {
    if (this.destroyed || this.deviceLost) return false;
    if (draft.extended && (!this.canDisplayExtended(draft.display) || s.compare !== 0 || s.editingCrop)) return false;
    const enc = this.device.createCommandEncoder();
    draft.encode(enc, grade, grade.enabled ? grade.lookLut?.strength : 0);
    this.writeStateUniforms(s, false, { colorSpace: draft.display, processedGeometry: geometry, extended: draft.extended });
    const original = this.original16Tex ?? this.originalTex;
    if (this.draftBindGroup?.texture !== draft.texture || this.draftBindGroup.original !== original) {
      this.draftBindGroup = { texture: draft.texture, original, bindings: this.imageBindGroup(draft.texture) };
    }
    this.encodeCanvas(enc, s, this.draftBindGroup.bindings);
    this.device.queue.submit([enc.finish()]);
    return true;
  }

  private encodeCanvas(enc: GpuCommandEncoderLike, s: DrawState, bg: GpuBindGroupLike): void {
    const target = this.ctx.getCurrentTexture();
    const pass = enc.beginRenderPass({
      colorAttachments: [{
        view: target.createView(),
        loadOp: 'clear',
        storeOp: 'store',
        clearValue: { r: s.surround, g: s.surround, b: s.surround, a: 1 },
      }],
    });
    pass.setPipeline(this.canvasPipeline);
    pass.setBindGroup(0, bg);
    pass.draw(6, 1, 0, 0);
    pass.end();
  }

  private ensureHistogramPipeline(): boolean {
    if (this.histPipeline) return true;
    if (this.histUnsupported || typeof this.device.createComputePipeline !== 'function') {
      this.histUnsupported = true;
      return false;
    }
    try {
      const mod = this.device.createShaderModule({ code: WGSL_HISTOGRAM_SHADER });
      const bgl = this.device.createBindGroupLayout({
        entries: [
          { binding: 0, visibility: GPU_SHADER_STAGE_COMPUTE, texture: { sampleType: 'float' } },
          { binding: 1, visibility: GPU_SHADER_STAGE_COMPUTE, buffer: { type: 'storage' } },
        ],
      });
      const layout = this.device.createPipelineLayout({ bindGroupLayouts: [bgl] });
      const pipeline = this.device.createComputePipeline({
        layout,
        compute: { module: mod, entryPoint: 'cs_main' },
      });
      const storage = this.device.createBuffer({
        size: HISTOGRAM_BYTES,
        usage: GPU_BUFFER_USAGE.STORAGE | GPU_BUFFER_USAGE.COPY_SRC | GPU_BUFFER_USAGE.COPY_DST,
      });
      const readback = this.device.createBuffer({
        size: HISTOGRAM_BYTES,
        usage: GPU_BUFFER_USAGE.MAP_READ | GPU_BUFFER_USAGE.COPY_DST,
      });
      this.histBindGroupLayout = bgl;
      this.histPipeline = pipeline;
      this.histStorageBuffer = storage;
      this.histReadbackBuffer = readback;
      return true;
    } catch {
      this.histUnsupported = true;
      return false;
    }
  }

  async renderOutputWithHistogram(
    s: DrawState,
    width: number,
    height: number,
    wantPixels: boolean,
  ): Promise<{ pixels: Uint8Array | null; histogram: Histogram | null }> {
    if (this.destroyed || this.deviceLost) return { pixels: null, histogram: null };
    if (!this.hasImage && !(s.compare === 2 && this.hasOriginal)) return { pixels: null, histogram: null };

    let pixels: Uint8Array | null = null;
    let histogram: Histogram | null = null;
    const run = async () => {
      if (this.destroyed || this.deviceLost) return;
      if (!this.offscreenTex || this.offscreenSize.width !== width || this.offscreenSize.height !== height) {
        this.offscreenTex?.destroy();
        this.offscreenTex = this.device.createTexture({
          size: { width, height, depthOrArrayLayers: 1 },
          format: 'rgba8unorm',
          usage: GPU_TEXTURE_USAGE.RENDER_ATTACHMENT | GPU_TEXTURE_USAGE.COPY_SRC | GPU_TEXTURE_USAGE.TEXTURE_BINDING,
        });
        this.offscreenSize = { width, height };
        this.histBindGroup = null;
      }

      const canComputeHist = this.ensureHistogramPipeline();
      const copyPixels = wantPixels || !canComputeHist;
      const unpaddedRow = width * 4;
      const bytesPerRow = Math.ceil(unpaddedRow / 256) * 256;
      const neededBytes = bytesPerRow * height;
      if (copyPixels && (!this.stagingBuffer || this.stagingBytes < neededBytes)) {
        this.stagingBuffer?.destroy();
        this.stagingBuffer = this.device.createBuffer({
          size: neededBytes,
          usage: GPU_BUFFER_USAGE.MAP_READ | GPU_BUFFER_USAGE.COPY_DST,
        });
        this.stagingBytes = neededBytes;
      }

      this.writeStateUniforms({ ...s, viewport: { width, height } }, true);
      const bg = this.ensureBindGroup();
      const enc = this.device.createCommandEncoder();
      const useCompute = canComputeHist &&
        typeof enc.beginComputePass === 'function' &&
        typeof enc.copyBufferToBuffer === 'function';
      if (useCompute && this.histStorageBuffer && !enc.clearBuffer) {
        this.device.queue.writeBuffer(this.histStorageBuffer, 0, ZERO_HIST_BINS);
      }

      const pass = enc.beginRenderPass({
        colorAttachments: [{
          view: this.offscreenTex.createView(),
          loadOp: 'clear',
          storeOp: 'store',
          clearValue: { r: s.surround, g: s.surround, b: s.surround, a: 1 },
        }],
      });
      pass.setPipeline(this.offscreenPipeline);
      pass.setBindGroup(0, bg);
      pass.draw(6, 1, 0, 0);
      pass.end();

      if (useCompute && this.histPipeline && this.histBindGroupLayout && this.histStorageBuffer && this.histReadbackBuffer) {
        enc.clearBuffer?.(this.histStorageBuffer, 0, HISTOGRAM_BYTES);
        if (!this.histBindGroup) {
          this.histBindGroup = this.device.createBindGroup({
            layout: this.histBindGroupLayout,
            entries: [
              { binding: 0, resource: this.offscreenTex.createView() },
              { binding: 1, resource: { buffer: this.histStorageBuffer } },
            ],
          });
        }
        const cpass = enc.beginComputePass!();
        cpass.setPipeline(this.histPipeline);
        cpass.setBindGroup(0, this.histBindGroup);
        cpass.dispatchWorkgroups(Math.ceil(width / 16), Math.ceil(height / 16), 1);
        cpass.end();
        enc.copyBufferToBuffer!(this.histStorageBuffer, 0, this.histReadbackBuffer, 0, HISTOGRAM_BYTES);
      }

      if (copyPixels && this.stagingBuffer) {
        enc.copyTextureToBuffer(
          { texture: this.offscreenTex, origin: { x: 0, y: 0, z: 0 } },
          { buffer: this.stagingBuffer, bytesPerRow, rowsPerImage: height },
          { width, height, depthOrArrayLayers: 1 },
        );
      }
      this.device.queue.submit([enc.finish()]);

      const reads: Promise<void>[] = [];
      if (useCompute && this.histReadbackBuffer) {
        const rb = this.histReadbackBuffer;
        reads.push((async () => {
          await rb.mapAsync(GPU_MAP_MODE.READ, 0, HISTOGRAM_BYTES);
          try {
            if (this.destroyed) return;
            const bins = new Uint32Array(rb.getMappedRange(0, HISTOGRAM_BYTES).slice(0));
            histogram = {
              r: bins.slice(0, 256),
              g: bins.slice(256, 512),
              b: bins.slice(512, 768),
              y: bins.slice(768, 1024),
              clippedLowAny: bins[1024] ?? 0,
              clippedHighAny: bins[1025] ?? 0,
            };
          } finally {
            try { rb.unmap(); } catch { /* Buffer may already be destroyed on unmount. */ }
          }
        })());
      }
      if (copyPixels && this.stagingBuffer) {
        const sb = this.stagingBuffer;
        reads.push((async () => {
          await sb.mapAsync(GPU_MAP_MODE.READ, 0, neededBytes);
          try {
            if (this.destroyed) return;
            const mapped = new Uint8Array(sb.getMappedRange(0, neededBytes));
            const tight = new Uint8Array(unpaddedRow * height);
            for (let y = 0; y < height; ++y) {
              const srcOff = y * bytesPerRow;
              tight.set(mapped.subarray(srcOff, srcOff + unpaddedRow), y * unpaddedRow);
            }
            pixels = tight;
          } finally {
            try { sb.unmap(); } catch { /* Buffer may already be destroyed on unmount. */ }
          }
        })());
      }
      await Promise.all(reads);
    };

    const next = this.readbackChain.then(run, run);
    this.readbackChain = next.catch(() => { /* Keep queue chain healthy on readback errors. */ });
    await next;
    return { pixels: wantPixels ? pixels : null, histogram };
  }

  async renderOutput(s: DrawState, width: number, height: number): Promise<Uint8Array | null> {
    return (await this.renderOutputWithHistogram(s, width, height, true)).pixels;
  }

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    this.bindGroup = null;
    this.histBindGroup = null;
    this.imageTex?.destroy();
    this.image16Tex?.destroy();
    this.originalTex?.destroy();
    this.original16Tex?.destroy();
    this.dummyRgba8.destroy();
    this.dummyRgba16.destroy();
    this.curvesTex.destroy();
    this.offscreenTex?.destroy();
    this.uniformBuffer.destroy();
    this.stagingBuffer?.destroy();
    this.histStorageBuffer?.destroy();
    this.histReadbackBuffer?.destroy();
    this.ctx.unconfigure?.();
    this.device.destroy();
  }
}
