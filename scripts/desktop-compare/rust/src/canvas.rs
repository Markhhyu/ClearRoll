use crate::Result;
use std::{
    fs,
    io::Write,
    path::Path,
    sync::{Arc, mpsc},
    time::Duration,
};
use wgpu::{CurrentSurfaceTexture, DeviceType, TextureFormat};
use winit::{dpi::PhysicalSize, window::Window};

pub const SIZE: PhysicalSize<u32> = PhysicalSize::new(960, 640);
const SOURCE: wgpu::Extent3d = wgpu::Extent3d {
    width: 1920,
    height: 1280,
    depth_or_array_layers: 1,
};
pub const BYTES: usize = (SOURCE.width * SOURCE.height * 4) as usize;
const SHADER: &str = include_str!("canvas.wgsl");

pub struct Canvas {
    surface: wgpu::Surface<'static>,
    format: TextureFormat,
    window: Arc<Window>,
    device: wgpu::Device,
    queue: wgpu::Queue,
    pipeline: wgpu::RenderPipeline,
    step: wgpu::Buffer,
    source: wgpu::Texture,
    bindings: wgpu::BindGroup,
    pub uploads: u32,
}

impl Canvas {
    // Stream mode starts without pixels. It keeps a single texture and binding
    // for the entire run, and never uses the synthetic step uniform.
    pub async fn new(window: Window, pixels: Option<&[u8]>) -> Result<Self> {
        let window = Arc::new(window);
        let instance = wgpu::Instance::new(wgpu::InstanceDescriptor {
            backends: wgpu::Backends::VULKAN,
            ..wgpu::InstanceDescriptor::new_without_display_handle()
        });
        let surface = instance.create_surface(window.clone())?;
        let adapter = instance
            .request_adapter(&wgpu::RequestAdapterOptions {
                power_preference: wgpu::PowerPreference::HighPerformance,
                compatible_surface: Some(&surface),
                ..Default::default()
            })
            .await?;
        let info = adapter.get_info();
        if !matches!(
            info.device_type,
            DeviceType::DiscreteGpu | DeviceType::IntegratedGpu
        ) {
            return Err(format!("physical GPU required, found {info:?}").into());
        }
        let (device, queue) = adapter.request_device(&Default::default()).await?;
        // Both ends carry display code values. Reject an sRGB-only swapchain.
        let caps = surface.get_capabilities(&adapter);
        let format = [TextureFormat::Bgra8Unorm, TextureFormat::Rgba8Unorm]
            .into_iter()
            .find(|f| caps.formats.contains(f))
            .ok_or("no unencoded RGBA8 or BGRA8 surface")?;
        let config = wgpu::SurfaceConfiguration {
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT,
            format,
            color_space: wgpu::SurfaceColorSpace::Auto,
            width: SIZE.width,
            height: SIZE.height,
            present_mode: wgpu::PresentMode::Fifo,
            desired_maximum_frame_latency: 2,
            alpha_mode: wgpu::CompositeAlphaMode::Opaque,
            view_formats: vec![],
        };
        surface.configure(&device, &config);
        println!(
            "adapter={:?} backend={:?} type={:?} format={format:?} present={:?} size={:?} origin={:?}",
            info.name,
            info.backend,
            info.device_type,
            config.present_mode,
            window.inner_size(),
            window.inner_position()
        );

        let shader = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: None,
            source: wgpu::ShaderSource::Wgsl(SHADER.into()),
        });
        let pipeline = device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: None,
            layout: None,
            vertex: wgpu::VertexState {
                module: &shader,
                entry_point: Some("vertex"),
                compilation_options: Default::default(),
                buffers: &[],
            },
            primitive: Default::default(),
            depth_stencil: None,
            multisample: Default::default(),
            fragment: Some(wgpu::FragmentState {
                module: &shader,
                entry_point: Some(if pixels.is_none() {
                    "stream"
                } else {
                    "fragment"
                }),
                compilation_options: Default::default(),
                targets: &[Some(format.into())],
            }),
            multiview_mask: None,
            cache: None,
        });
        let step = device.create_buffer(&wgpu::BufferDescriptor {
            label: None,
            size: 4,
            usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        let mut uploads = 0;
        let (source, bindings) =
            create_source(&device, &queue, &pipeline, &step, pixels, &mut uploads);
        Ok(Self {
            surface,
            format,
            window,
            device,
            queue,
            pipeline,
            step,
            source,
            bindings,
            uploads,
        })
    }

    pub fn present(
        &mut self,
        n: u8,
        replacement: Option<&[u8]>,
        fence_run: Option<&Path>,
    ) -> Result<()> {
        if let Some(pixels) = replacement {
            (self.source, self.bindings) = create_source(
                &self.device,
                &self.queue,
                &self.pipeline,
                &self.step,
                Some(pixels),
                &mut self.uploads,
            );
        }
        self.queue
            .write_buffer(&self.step, 0, &u32::from(n).to_le_bytes());
        let index = self.submit(false)?;
        if let Some(run) = fence_run {
            self.complete(index, run, n, matches!(n, 0 | 1 | 4 | 52))?;
        }
        Ok(())
    }

    pub fn upload_stream(&mut self, pixels: &[u8]) {
        write_source(&self.queue, &self.source, pixels, &mut self.uploads);
    }

    pub fn present_stream(&self, run: &Path, seq: u8, check: bool) -> Result<()> {
        let index = self.submit(seq == 0)?;
        self.complete(index, run, seq, check)
    }

    fn submit(&self, clear_only: bool) -> Result<wgpu::SubmissionIndex> {
        if self.window.inner_size() != SIZE {
            return Err("client area changed during comparison".into());
        }
        let frame = match self.surface.get_current_texture() {
            CurrentSurfaceTexture::Success(frame) | CurrentSurfaceTexture::Suboptimal(frame) => {
                frame
            }
            status => return Err(format!("surface acquire failed: {status:?}").into()),
        };
        let mut encoder = self.device.create_command_encoder(&Default::default());
        self.draw(&mut encoder, &frame.texture, clear_only);
        let index = self
            .queue
            .submit([encoder.finish()])
            .ok_or("GPU submission failed")?;
        self.window.pre_present_notify();
        self.queue.present(frame);
        Ok(index)
    }

    fn complete(&self, index: wgpu::SubmissionIndex, run: &Path, n: u8, check: bool) -> Result<()> {
        // This records GPU completion only. It cannot attest to DWM scanout.
        self.wait(index)?;
        let mut done = fs::File::create(run.join("done.txt"))?;
        write!(done, "{n}")?;
        done.flush()?;
        drop(done);
        if check {
            self.readback(run, n)?;
        }
        Ok(())
    }

    fn draw(&self, encoder: &mut wgpu::CommandEncoder, target: &wgpu::Texture, clear_only: bool) {
        let view = target.create_view(&Default::default());
        let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
            color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                view: &view,
                depth_slice: None,
                resolve_target: None,
                ops: wgpu::Operations {
                    load: wgpu::LoadOp::Clear(wgpu::Color::BLACK),
                    store: wgpu::StoreOp::Store,
                },
            })],
            ..Default::default()
        });
        if !clear_only {
            pass.set_pipeline(&self.pipeline);
            pass.set_bind_group(0, &self.bindings, &[]);
            pass.draw(0..3, 0..1);
        }
    }

    fn wait(&self, index: wgpu::SubmissionIndex) -> Result<()> {
        self.device.poll(wgpu::PollType::Wait {
            submission_index: Some(index),
            timeout: Some(Duration::from_secs(5)),
        })?;
        Ok(())
    }

    // Repeat the exact pass with the same step and bindings after signalling.
    // Finish the copy before the event loop can observe another step or exit.
    fn readback(&self, run: &Path, n: u8) -> Result<()> {
        const STRIDE: u32 = SIZE.width * 4;
        const _: () = assert!(STRIDE.is_multiple_of(wgpu::COPY_BYTES_PER_ROW_ALIGNMENT));
        let size = wgpu::Extent3d {
            width: SIZE.width,
            height: SIZE.height,
            depth_or_array_layers: 1,
        };
        let target = self.device.create_texture(&wgpu::TextureDescriptor {
            label: None,
            size,
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: self.format,
            usage: wgpu::TextureUsages::RENDER_ATTACHMENT | wgpu::TextureUsages::COPY_SRC,
            view_formats: &[],
            texture_binding_view_dimension: None,
        });
        let staging = self.device.create_buffer(&wgpu::BufferDescriptor {
            label: None,
            size: u64::from(STRIDE * SIZE.height),
            usage: wgpu::BufferUsages::COPY_DST | wgpu::BufferUsages::MAP_READ,
            mapped_at_creation: false,
        });
        let mut encoder = self.device.create_command_encoder(&Default::default());
        self.draw(&mut encoder, &target, false);
        encoder.copy_texture_to_buffer(
            target.as_image_copy(),
            wgpu::TexelCopyBufferInfo {
                buffer: &staging,
                layout: wgpu::TexelCopyBufferLayout {
                    offset: 0,
                    bytes_per_row: Some(STRIDE),
                    rows_per_image: None,
                },
            },
            size,
        );
        let index = self
            .queue
            .submit([encoder.finish()])
            .ok_or("copy submission failed")?;
        let slice = staging.slice(..);
        let (tx, rx) = mpsc::channel();
        slice.map_async(wgpu::MapMode::Read, move |result| {
            let _ = tx.send(result);
        });
        self.wait(index)?;
        rx.try_recv()??;
        let mut rgba = slice.get_mapped_range()?.to_vec();
        staging.unmap();
        if self.format == TextureFormat::Bgra8Unorm {
            for pixel in rgba.as_chunks_mut::<4>().0 {
                pixel.swap(0, 2);
            }
        }
        let temp = run.join(format!("pixels-{n}.part"));
        fs::write(&temp, rgba)?;
        fs::rename(temp, run.join(format!("pixels-{n}.rgba")))?;
        Ok(())
    }
}

fn create_source(
    device: &wgpu::Device,
    queue: &wgpu::Queue,
    pipeline: &wgpu::RenderPipeline,
    step: &wgpu::Buffer,
    pixels: Option<&[u8]>,
    uploads: &mut u32,
) -> (wgpu::Texture, wgpu::BindGroup) {
    let texture = device.create_texture(&wgpu::TextureDescriptor {
        label: None,
        size: SOURCE,
        mip_level_count: 1,
        sample_count: 1,
        dimension: wgpu::TextureDimension::D2,
        format: TextureFormat::Rgba8Unorm,
        usage: wgpu::TextureUsages::COPY_DST | wgpu::TextureUsages::TEXTURE_BINDING,
        view_formats: &[],
        texture_binding_view_dimension: None,
    });
    if let Some(initial) = pixels {
        write_source(queue, &texture, initial, uploads);
    }
    let view = texture.create_view(&Default::default());
    let entries = [
        wgpu::BindGroupEntry {
            binding: 0,
            resource: wgpu::BindingResource::TextureView(&view),
        },
        wgpu::BindGroupEntry {
            binding: 1,
            resource: step.as_entire_binding(),
        },
    ];
    // The stream entry point only references group 0 binding 0.
    let bindings = device.create_bind_group(&wgpu::BindGroupDescriptor {
        label: None,
        layout: &pipeline.get_bind_group_layout(0),
        entries: if pixels.is_none() {
            &entries[..1]
        } else {
            &entries
        },
    });
    (texture, bindings)
}

fn write_source(queue: &wgpu::Queue, texture: &wgpu::Texture, pixels: &[u8], uploads: &mut u32) {
    queue.write_texture(
        texture.as_image_copy(),
        pixels,
        wgpu::TexelCopyBufferLayout {
            offset: 0,
            bytes_per_row: Some(SOURCE.width * 4),
            rows_per_image: None,
        },
        SOURCE,
    );
    *uploads += 1;
}

#[cfg(test)]
mod tests {
    #[test]
    fn all_shader_entries_validate_and_translate_to_spirv() {
        use naga::ShaderStage;
        use naga::back::spv;
        use naga::valid::{Capabilities, ValidationFlags, Validator};
        let module = naga::front::wgsl::parse_str(super::SHADER).unwrap();
        let info = Validator::new(ValidationFlags::all(), Capabilities::empty())
            .validate(&module)
            .unwrap();
        for (shader_stage, name) in [
            (ShaderStage::Vertex, "vertex"),
            (ShaderStage::Fragment, "fragment"),
            (ShaderStage::Fragment, "stream"),
        ] {
            let entry = module
                .entry_points
                .iter()
                .position(|e| e.name == name)
                .unwrap();
            let usage = info.get_entry_point(entry);
            let mut bindings = module
                .global_variables
                .iter()
                .filter(|(handle, _)| !usage[*handle].is_empty())
                .filter_map(|(_, var)| var.binding.as_ref().map(|b| (b.group, b.binding)))
                .collect::<Vec<_>>();
            bindings.sort_unstable();
            let expected: &[(u32, u32)] = match name {
                "stream" => &[(0, 0)],
                "fragment" => &[(0, 0), (0, 1)],
                _ => &[],
            };
            assert_eq!(bindings, expected, "unexpected bindings for {name}");
            let stage = spv::PipelineOptions {
                shader_stage,
                entry_point: name.into(),
            };
            spv::write_vec(&module, &info, &Default::default(), Some(&stage)).unwrap();
        }
    }
}
