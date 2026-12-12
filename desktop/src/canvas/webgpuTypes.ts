// Minimal structural TypeScript interfaces for the WebGPU subset used by
// `WebGPURenderer`, keeping the desktop package free of `@webgpu/types` churn.

export const GPU_BUFFER_USAGE = {
  MAP_READ: 0x0001,
  COPY_SRC: 0x0004,
  COPY_DST: 0x0008,
  UNIFORM: 0x0040,
  STORAGE: 0x0080,
} as const;

export const GPU_TEXTURE_USAGE = {
  COPY_SRC: 0x0001,
  COPY_DST: 0x0002,
  TEXTURE_BINDING: 0x0004,
  STORAGE_BINDING: 0x0008,
  RENDER_ATTACHMENT: 0x0010,
} as const;

export const GPU_MAP_MODE = {
  READ: 0x0001,
} as const;

export interface GpuTextureViewLike {
  readonly label?: string;
}

export interface GpuTextureLike {
  readonly width: number;
  readonly height: number;
  createView(descriptor?: { baseMipLevel: number; mipLevelCount: number }): GpuTextureViewLike;
  destroy(): void;
}

export interface GpuBufferLike {
  mapAsync(mode: number, offset?: number, size?: number): Promise<void>;
  getMappedRange(offset?: number, size?: number): ArrayBuffer;
  unmap(): void;
  destroy(): void;
}

export interface GpuSamplerLike {
  readonly label?: string;
}

export interface GpuBindGroupLayoutLike {
  readonly label?: string;
}

export interface GpuBindGroupLike {
  readonly label?: string;
}

export interface GpuPipelineLayoutLike {
  readonly label?: string;
}

export interface GpuShaderModuleLike {
  readonly label?: string;
}

export interface GpuRenderPipelineLike {
  getBindGroupLayout?(index: number): GpuBindGroupLayoutLike;
}

export interface GpuComputePipelineLike {
  getBindGroupLayout?(index: number): GpuBindGroupLayoutLike;
}

export interface GpuComputePassEncoderLike {
  setPipeline(pipeline: GpuComputePipelineLike): void;
  setBindGroup(index: number, bindGroup: GpuBindGroupLike): void;
  dispatchWorkgroups(workgroupCountX: number, workgroupCountY?: number, workgroupCountZ?: number): void;
  end(): void;
}

export interface GpuCommandBufferLike {
  readonly label?: string;
}

export interface GpuRenderPassEncoderLike {
  setPipeline(pipeline: GpuRenderPipelineLike): void;
  setBindGroup(index: number, bindGroup: GpuBindGroupLike): void;
  draw(vertexCount: number, instanceCount?: number, firstVertex?: number, firstInstance?: number): void;
  end(): void;
}

export interface GpuCommandEncoderLike {
  beginRenderPass(descriptor: {
    colorAttachments: Array<{
      view: GpuTextureViewLike;
      loadOp: 'clear' | 'load';
      storeOp: 'store' | 'discard';
      clearValue?: { r: number; g: number; b: number; a: number };
    }>;
  }): GpuRenderPassEncoderLike;
  copyTextureToBuffer(
    source: { texture: GpuTextureLike; origin?: { x: number; y: number; z: number } },
    destination: { buffer: GpuBufferLike; bytesPerRow: number; rowsPerImage?: number },
    copySize: { width: number; height: number; depthOrArrayLayers: number },
  ): void;
  beginComputePass?(): GpuComputePassEncoderLike;
  copyBufferToBuffer?(
    source: GpuBufferLike,
    sourceOffset: number,
    destination: GpuBufferLike,
    destinationOffset: number,
    size: number,
  ): void;
  clearBuffer?(buffer: GpuBufferLike, offset?: number, size?: number): void;
  finish(): GpuCommandBufferLike;
}

export interface GpuQueueLike {
  writeBuffer(
    buffer: GpuBufferLike,
    bufferOffset: number,
    data: ArrayBufferView | ArrayBuffer,
    dataOffset?: number,
    size?: number,
  ): void;
  writeTexture(
    destination: { texture: GpuTextureLike; origin?: { x: number; y: number; z: number } },
    data: ArrayBufferView | ArrayBuffer,
    dataLayout: { offset?: number; bytesPerRow: number; rowsPerImage?: number },
    size: { width: number; height: number; depthOrArrayLayers: number },
  ): void;
  submit(commandBuffers: GpuCommandBufferLike[]): void;
}

export interface GpuDeviceLike {
  readonly queue: GpuQueueLike;
  readonly limits: {
    readonly maxTextureDimension2D: number;
    readonly maxStorageBufferBindingSize?: number;
    readonly maxBufferSize?: number;
  };
  readonly lost?: Promise<{ reason?: string; message?: string }>;
  createShaderModule(descriptor: { code: string }): GpuShaderModuleLike;
  createBuffer(descriptor: { size: number; usage: number }): GpuBufferLike;
  createTexture(descriptor: {
    size: { width: number; height: number; depthOrArrayLayers?: number };
    format: string;
    usage: number;
    mipLevelCount?: number;
  }): GpuTextureLike;
  createSampler(descriptor: {
    magFilter: 'nearest' | 'linear';
    minFilter: 'nearest' | 'linear';
    mipmapFilter?: 'nearest' | 'linear';
    addressModeU?: 'clamp-to-edge';
    addressModeV?: 'clamp-to-edge';
  }): GpuSamplerLike;
  createBindGroupLayout(descriptor: {
    entries: Array<{
      binding: number;
      visibility: number;
      buffer?: { type: 'uniform' | 'storage' };
      texture?: { sampleType: 'float' | 'uint' | 'unfilterable-float' };
      sampler?: { type: 'filtering' | 'non-filtering' };
    }>;
  }): GpuBindGroupLayoutLike;
  createPipelineLayout(descriptor: { bindGroupLayouts: GpuBindGroupLayoutLike[] }): GpuPipelineLayoutLike;
  createBindGroup(descriptor: {
    layout: GpuBindGroupLayoutLike;
    entries: Array<{ binding: number; resource: GpuTextureViewLike | GpuSamplerLike | { buffer: GpuBufferLike } }>;
  }): GpuBindGroupLike;
  createRenderPipeline(descriptor: {
    layout: GpuPipelineLayoutLike | 'auto';
    vertex: { module: GpuShaderModuleLike; entryPoint: string };
    fragment: {
      module: GpuShaderModuleLike;
      entryPoint: string;
      targets: Array<{ format: string }>;
    };
    primitive?: { topology: 'triangle-list' };
  }): GpuRenderPipelineLike;
  createComputePipeline?(descriptor: {
    layout: GpuPipelineLayoutLike | 'auto';
    compute: { module: GpuShaderModuleLike; entryPoint: string };
  }): GpuComputePipelineLike;
  pushErrorScope?(filter: 'validation' | 'out-of-memory' | 'internal'): void;
  popErrorScope?(): Promise<{ message: string } | null>;
  createCommandEncoder(): GpuCommandEncoderLike;
  destroy(): void;
}

export interface GpuAdapterLike {
  requestDevice(): Promise<GpuDeviceLike>;
}

export interface GpuCanvasConfigurationLike {
  device: GpuDeviceLike;
  format: string;
  usage?: number;
  colorSpace?: 'srgb' | 'display-p3';
  alphaMode?: 'opaque' | 'premultiplied';
  toneMapping?: { mode: 'standard' | 'extended' };
}

export interface GpuCanvasContextLike {
  configure(config: GpuCanvasConfigurationLike): void;
  getConfiguration?(): GpuCanvasConfigurationLike | null;
  unconfigure?(): void;
  getCurrentTexture(): GpuTextureLike;
}

export interface GpuNavigatorLike {
  requestAdapter(options?: { powerPreference?: 'high-performance' | 'low-power' }): Promise<GpuAdapterLike | null>;
  getPreferredCanvasFormat(): string;
}
