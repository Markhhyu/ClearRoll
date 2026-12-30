mod canvas;
mod stream;

use canvas::Canvas;
use std::{
    env, fs,
    path::PathBuf,
    time::{Duration, Instant},
};
use stream::Stream;
#[cfg(windows)]
use winit::platform::windows::{CornerPreference, WindowAttributesExtWindows};
use winit::{
    application::ApplicationHandler,
    dpi::PhysicalPosition,
    event::WindowEvent,
    event_loop::{ActiveEventLoop, ControlFlow, EventLoop},
    window::{Window, WindowId, WindowLevel},
};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

struct App {
    run: PathBuf,
    stream: Option<Stream>,
    step_file: PathBuf,
    fence: bool,
    pixels: Vec<u8>,
    reupload: bool,
    canvas: Option<Canvas>,
    current: u8,
    frames: u32,
    deadline: Instant,
    result: Result<()>,
}

fn parse_step(text: &str) -> Option<u8> {
    let text = text.trim_ascii();
    if text.bytes().all(|c| c.is_ascii_digit()) {
        text.parse().ok()
    } else {
        None
    }
}

impl App {
    fn start(&mut self, event_loop: &ActiveEventLoop) -> Result<()> {
        let attrs = Window::default_attributes()
            .with_title("CRBench-rust")
            .with_inner_size(canvas::SIZE)
            .with_position(PhysicalPosition::new(80, 100))
            .with_resizable(false)
            .with_decorations(false)
            .with_transparent(false)
            .with_active(false)
            .with_window_level(WindowLevel::AlwaysOnTop);
        #[cfg(windows)]
        let attrs = attrs
            .with_corner_preference(CornerPreference::DoNotRound)
            .with_border_color(None);
        let window = event_loop.create_window(attrs)?;
        let pixels = self.stream.is_none().then_some(self.pixels.as_slice());
        let mut canvas = pollster::block_on(Canvas::new(window, pixels))?;
        if self.stream.is_some() {
            canvas.present_stream(&self.run, 0, false)?;
        } else {
            canvas.present(0, None, self.fence.then_some(self.run.as_path()))?;
            self.frames = 1;
        }
        self.canvas = Some(canvas);
        Ok(())
    }
}

impl ApplicationHandler for App {
    fn resumed(&mut self, event_loop: &ActiveEventLoop) {
        if self.canvas.is_none() {
            self.result = self.start(event_loop);
            if self.result.is_err() {
                event_loop.exit();
            }
        }
    }

    fn window_event(&mut self, event_loop: &ActiveEventLoop, _: WindowId, event: WindowEvent) {
        if matches!(event, WindowEvent::CloseRequested) {
            event_loop.exit();
        }
    }

    fn about_to_wait(&mut self, event_loop: &ActiveEventLoop) {
        if event_loop.exiting() {
            return;
        }
        if Instant::now() >= self.deadline {
            self.result = Err("controller timeout".into());
            event_loop.exit();
            return;
        }
        event_loop.set_control_flow(ControlFlow::wait_duration(Duration::from_millis(1)));
        let Some(canvas) = &mut self.canvas else {
            return;
        };
        // The controller may be replacing step.txt during this poll.
        let text = match fs::read_to_string(&self.step_file) {
            Ok(text) => text,
            Err(err) if self.stream.is_some() && err.kind() != std::io::ErrorKind::NotFound => {
                self.result = Err(err.into());
                event_loop.exit();
                return;
            }
            Err(_) => return,
        };
        if let Some(stream) = &mut self.stream {
            match stream.advance(canvas, &self.run, &text) {
                Ok(true) => {}
                Ok(false) => event_loop.exit(),
                Err(err) => {
                    self.result = Err(err);
                    event_loop.exit();
                }
            }
            return;
        }
        match parse_step(&text) {
            Some(255) => event_loop.exit(),
            Some(n) if n != self.current => {
                let replacement = self.reupload.then_some(self.pixels.as_slice());
                self.result =
                    canvas.present(n, replacement, self.fence.then_some(self.run.as_path()));
                if self.result.is_err() {
                    event_loop.exit();
                    return;
                }
                self.current = n;
                self.frames += 1;
            }
            _ => {}
        }
    }
}

fn main() -> Result<()> {
    let start = Instant::now();
    let mut args = env::args_os().skip(1);
    let (Some(run), None) = (args.next(), args.next()) else {
        return Err("usage: crbench-rust RUN_DIRECTORY".into());
    };
    let run = PathBuf::from(run);
    let map = env::var_os("CR_STREAM_MAP").filter(|s| !s.is_empty());
    let (stream, pixels, reupload, fence, deadline) = if let Some(name) = map {
        if !run.is_absolute() {
            return Err("expected an absolute stream run directory".into());
        }
        let deadline = start + Duration::from_secs(240);
        // The event-loop deadline alone cannot bound a blocked window or driver.
        std::thread::spawn(move || {
            std::thread::sleep(deadline.saturating_duration_since(Instant::now()));
            eprintln!("stream process timeout after 240 s");
            std::process::exit(1);
        });
        (
            Some(Stream::open(&name)?),
            Vec::new(),
            false,
            false,
            deadline,
        )
    } else {
        let pixels = fs::read(run.join("input.rgba"))?;
        if pixels.len() != canvas::BYTES {
            return Err("expected 1920 x 1280 RGBA8 input".into());
        }
        (
            None,
            pixels,
            run.join("upload.flag").try_exists()?,
            run.join("fence.flag").try_exists()?,
            start + Duration::from_secs(45),
        )
    };
    let mode = if reupload { "upload" } else { "resident" };
    let mut app = App {
        step_file: run.join("step.txt"),
        run,
        stream,
        fence,
        pixels,
        reupload,
        canvas: None,
        current: 0,
        frames: 0,
        deadline,
        result: Ok(()),
    };
    EventLoop::new()?.run_app(&mut app)?;
    let uploads = app.canvas.as_ref().map_or(0, |canvas| canvas.uploads);
    if let Some(stream) = &app.stream {
        println!("STREAM frames={} uploads={uploads}", stream.frames());
    } else {
        println!("mode={mode} frames={} uploads={uploads}", app.frames);
    }
    app.result
}

#[cfg(test)]
mod tests {
    use super::parse_step;

    #[test]
    fn controller_step_is_an_ascii_byte_value() {
        for malformed in ["", " ", "-1", "+3", "256", "1a", "1.0", "１"] {
            assert_eq!(parse_step(malformed), None);
        }
        assert_eq!(parse_step("0"), Some(0));
        assert_eq!(parse_step("254\r\n"), Some(254));
        assert_eq!(parse_step("255"), Some(255));
    }
}
