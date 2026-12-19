// Executed in a fresh browser context for each library and provider.
export async function evaluate({ kind, disableGPU }) {
  if (disableGPU) Object.defineProperty(navigator, 'gpu', { value: undefined });
  const adapter = kind === 'webgpu' ? await navigator.gpu?.requestAdapter() : null;
  const ep = kind === 'webgpu' && !adapter ? 'wasm' : kind;
  // Observe devices requested by the library and dispatches in each isolated context.
  const devices = [];
  let dispatches = 0;
  if (ep === 'webgpu') {
    const request = GPUAdapter.prototype.requestDevice;
    GPUAdapter.prototype.requestDevice = async function (...args) {
      const device = await request.apply(this, args);
      devices.push({ vendor: this.info.vendor, fallback: this.info.isFallbackAdapter });
      return device;
    };
    const dispatch = GPUComputePassEncoder.prototype.dispatchWorkgroups;
    GPUComputePassEncoder.prototype.dispatchWorkgroups = function (...args) {
      dispatches++;
      return dispatch.apply(this, args);
    };
  }
  const size = 640,
    area = size * size;
  const image = new ImageData(size, size);
  const planar = new Float32Array(3 * area);
  for (let i = 0; i < area; ++i) {
    for (let c = 0; c < 3; ++c) {
      const value = (i * 7 + 17 * Math.floor(i / size) + 61 * c) % 256;
      image.data[4 * i + c] = value;
      planar[(2 - c) * area + i] = value;
    }
    image.data[4 * i + 3] = 255;
  }
  const model = new Uint8Array(await (await fetch('/weights')).arrayBuffer());
  const started = performance.now();
  if (kind === 'vision') {
    const { FaceLandmarker } = await import('/vision_bundle.mjs');
    const detector = await FaceLandmarker.createFromOptions(
      {
        wasmLoaderPath: location.origin + '/vision_wasm_internal.js',
        wasmBinaryPath: location.origin + '/vision_wasm_internal.wasm',
      },
      {
        baseOptions: { modelAssetBuffer: model, delegate: 'CPU' },
        runningMode: 'IMAGE',
        numFaces: 3,
        minFaceDetectionConfidence: 0.6,
        minFacePresenceConfidence: 0.65,
      },
    );
    try {
      const initMs = performance.now() - started;
      const runs = [0, 1].map(() => {
        const t = performance.now();
        const faces = detector.detect(image).faceLandmarks.length;
        return { ms: performance.now() - t, faces };
      });
      return { ep, initMs, runs };
    } finally {
      detector.close();
    }
  }
  const ort = await import('/ort.' + ep + '.min.mjs');
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = location.origin + '/';
  const session = await ort.InferenceSession.create(model, {
    executionProviders: [ep],
    ...(ep === 'webgpu' && { preferredOutputLocation: 'gpu-buffer' }),
  });
  const runs = [];
  try {
    const initMs = performance.now() - started;
    const inputs = { [session.inputNames[0]]: new ort.Tensor('float32', planar, [1, 3, size, size]) };
    for (let n = 0; n < 2; ++n) {
      const t = performance.now();
      dispatches = 0;
      const output = await session.run(inputs);
      const heads = {};
      for (const [name, tensor] of Object.entries(output)) {
        const { dims, type, location } = tensor;
        const data = await tensor.getData();
        heads[name] = { dims, type, location, data };
      }
      const ms = performance.now() - t;
      for (const [key, head] of Object.entries(heads)) {
        const { data } = head;
        head.bytes = new Uint8Array(data.buffer, data.byteOffset, data.byteLength).toBase64();
        delete head.data;
        output[key].dispose();
      }
      runs.push({ ms, heads, dispatches });
    }
    return { ep, initMs, runs, devices };
  } finally {
    await session.release();
  }
}
