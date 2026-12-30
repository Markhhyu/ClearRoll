#![windows_subsystem = "windows"]
use std::{
    fs,
    path::PathBuf,
    thread,
    time::{Duration, Instant},
};
mod stream;
use tauri::{Manager, PhysicalPosition, PhysicalSize};
#[allow(dead_code)]
#[path = "../../../../desktop/src-tauri/src/frame_transport.rs"]
mod frame_transport;
#[allow(dead_code)]
#[path = "../../../../desktop/src-tauri/src/shm_ring.rs"]
mod shm_ring;
use frame_transport::FrameTransport;

#[tauri::command]
fn report(text: String, dir: tauri::State<PathBuf>) {
    let _ = fs::write(dir.join("web.json"), text);
}

#[tauri::command]
fn done(n: u8, dir: tauri::State<PathBuf>) -> Result<(), String> {
    fs::write(dir.join("done.txt"), n.to_string()).map_err(|e| e.to_string())
}

#[tauri::command]
fn sample(req: tauri::ipc::Request<'_>, dir: tauri::State<PathBuf>) -> Result<(), String> {
    let n = req
        .headers()
        .get("x-frame")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u8>().ok())
        .ok_or("missing step")?;
    match req.body() {
        tauri::ipc::InvokeBody::Raw(b)
            if b.len() == 960 * 640 * 4
                && ([0, 1, 4, 52].contains(&n)
                    || (std::env::var_os("CR_STREAM_MAP").is_some() && (1..=240).contains(&n))) =>
        {
            let tmp = dir.join("pixels.part");
            fs::write(&tmp, b).map_err(|e| e.to_string())?;
            fs::rename(tmp, dir.join(format!("pixels-{n}.rgba"))).map_err(|e| e.to_string())
        }
        _ => Err("invalid frame payload".into()),
    }
}

// All COM calls are on the WebView thread. A fresh mapping for each immutable
// synthetic frame avoids cross-frame reuse while the JS consumer is active.
fn post(view: tauri::webview::PlatformWebview, data: &[u8], n: u8) -> windows_core::Result<()> {
    use webview2_com::Microsoft::Web::WebView2::Win32::{
        COREWEBVIEW2_SHARED_BUFFER_ACCESS_READ_ONLY, ICoreWebView2_17, ICoreWebView2Environment12,
    };
    use windows_core::{HSTRING, Interface};
    let metadata = HSTRING::from(format!("{{\"n\":{n}}}"));
    // SAFETY: the COM handles live for the whole call. The just-created buffer has
    // data.len() writable bytes, distinct from data. No native writes after posting.
    unsafe {
        let env: ICoreWebView2Environment12 = view.environment().cast()?;
        let web: ICoreWebView2_17 = view.controller().CoreWebView2()?.cast()?;
        let buffer = env.CreateSharedBuffer(data.len() as u64)?;
        let mut output = std::ptr::null_mut();
        buffer.Buffer(&mut output)?;
        assert!(!output.is_null());
        std::ptr::copy_nonoverlapping(data.as_ptr(), output, data.len());
        web.PostSharedBufferToScript(
            &buffer,
            COREWEBVIEW2_SHARED_BUFFER_ACCESS_READ_ONLY,
            &metadata,
        )
    }
}

fn main() {
    let dir = PathBuf::from(std::env::args_os().nth(1).unwrap())
        .canonicalize()
        .unwrap();
    let streaming = std::env::var_os("CR_STREAM_MAP").is_some();
    let bytes = if streaming {
        vec![0; 1920 * 1280 * 4]
    } else {
        fs::read(dir.join("input.rgba")).unwrap()
    };
    assert_eq!(bytes.len(), 1920 * 1280 * 4);
    let fenced = dir.join("fence.flag").exists();
    let transport = dir.join("transport.flag").exists();
    let paired = dir.join("paired.flag").exists();
    let shared = dir.join("shared.flag").exists();
    assert!(!shared || (paired && transport));
    let upload = dir.join("upload.flag").exists() || transport;
    tauri::Builder::default()
        .manage(dir.clone())
        .manage(FrameTransport::new())
        .invoke_handler(tauri::generate_handler![report,done,sample])
        .register_uri_scheme_protocol("spkframe", |ctx, req| {
            let bytes = req.uri().path().trim_start_matches('/').parse::<u64>().ok()
                .and_then(|id| ctx.app_handle().state::<FrameTransport>().take(id));
            tauri::http::Response::builder()
                .status(if bytes.is_some() { 200 } else { 404 })
                .header("Content-Type","application/octet-stream")
                .header("Cache-Control","no-store")
                .header("Access-Control-Allow-Origin","*")
                .body(bytes.unwrap_or_default()).unwrap()
        })
        .setup(move |app| {
            let w = app.get_webview_window("main").unwrap();
            w.set_size(PhysicalSize::new(960_u32,640_u32))?;
            w.set_position(PhysicalPosition::new(80_i32,100_i32))?;
            w.show()?;
            if streaming {
                stream::run(app.handle().clone(), w, dir);
                return Ok(());
            }
            let id = w.state::<FrameTransport>().insert_with_policy(bytes.clone(), false);
            let handle = app.handle().clone();
            thread::spawn(move || {
                let start = Instant::now();
                let step = dir.join("step.txt");
                let mut last = None;
                while start.elapsed().as_secs() < 45 {
                    if let Some(n) = fs::read_to_string(&step).ok().and_then(|s| s.trim().parse::<u8>().ok()) {
                        if n == 255 {
                            let _ = w.eval("window.finish?.();");
                            for _ in 0..200 {
                                if fs::read_to_string(dir.join("web.json")).is_ok_and(|s| s.contains("\"last\":52")) { break; }
                                thread::sleep(Duration::from_millis(5));
                            }
                            break;
                        }
                        if n == 0 && last.is_none() {
                            let _ = w.eval(format!("if(window.beginFrame && !window.started) window.beginFrame({id},{upload},{fenced},{paired},{shared});"));
                            if dir.join("web.json").exists() { last = Some(0); }
                            thread::sleep(Duration::from_millis(5));
                            continue;
                        }
                        if last != Some(n) {
                            if transport {
                                let mut frame = bytes.clone();
                                // (1,0) has opposite x/y parity, never sampled by this shader.
                                if paired { frame[4..7].copy_from_slice(&[n,255-n,85]); }
                                if shared {
                                    if w.with_webview(move |view| {
                                        if let Err(e) = post(view, &frame, n) {
                                            eprintln!("shared buffer post failed: {e}");
                                        }
                                    }).is_err() { break; }
                                } else {
                                    let id = w.state::<FrameTransport>().insert_with_policy(frame, false);
                                    if w.eval(format!("window.advance({n},{id})")).is_err() { break; }
                                }
                            } else if w.eval(format!("window.advance({n},0)")).is_err() { break; }
                            last = Some(n);
                        }
                    }
                    thread::sleep(Duration::from_millis(1));
                }
                handle.exit(0);
            });
            Ok(())
        })
        .run(tauri::generate_context!()).unwrap();
}
