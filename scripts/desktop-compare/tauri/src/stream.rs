//! Windows research adapter. The controller owns the real host's leases.
use std::{
    cell::RefCell,
    ffi::c_void,
    fs,
    path::PathBuf,
    sync::atomic::{AtomicU32, Ordering},
    thread,
    time::{Duration, Instant},
};
use tauri::{AppHandle, WebviewWindow};
use webview2_com::Microsoft::Web::WebView2::Win32::{
    COREWEBVIEW2_SHARED_BUFFER_ACCESS_READ_ONLY, ICoreWebView2_17, ICoreWebView2Environment12,
    ICoreWebView2SharedBuffer,
};
use windows_core::{HSTRING, Interface};

const CAP: usize = 144 * 1024 * 1024;
const LEN: usize = 1920 * 1280 * 4;
unsafe extern "system" {
    fn OpenFileMappingW(access: u32, inherit: i32, name: *const u16) -> *mut c_void;
    fn MapViewOfFile(h: *mut c_void, access: u32, hi: u32, lo: u32, len: usize) -> *mut u8;
    fn UnmapViewOfFile(ptr: *const c_void) -> i32;
    fn CloseHandle(h: *mut c_void) -> i32;
}

struct Source(*mut u8);
impl Drop for Source {
    fn drop(&mut self) {
        // SAFETY: the view belongs to this Source on the WebView thread.
        unsafe {
            UnmapViewOfFile(self.0.cast());
        }
    }
}

impl Source {
    fn open() -> Self {
        let name = std::env::var("CR_STREAM_MAP").unwrap();
        assert!(name.starts_with("Local\\ClearRoll-shm-"));
        let wide: Vec<u16> = name.encode_utf16().chain(Some(0)).collect();
        // SAFETY: NUL-terminated name and a read-only mapping with the exact ring size.
        unsafe {
            let h = OpenFileMappingW(4, 0, wide.as_ptr());
            assert!(!h.is_null());
            let ptr = MapViewOfFile(h, 4, 0, 0, 64 + 3 * CAP);
            CloseHandle(h);
            assert!(!ptr.is_null());
            let src = Self(ptr);
            let hdr = std::slice::from_raw_parts(ptr.cast::<u32>(), 4);
            assert_eq!(hdr, &[0x53504b53, 1, 3, CAP as u32]);
            src
        }
    }
}

struct Bridge {
    ring: Source,
    web: ICoreWebView2_17,
    shared: ICoreWebView2SharedBuffer,
}
thread_local! { static BRIDGE: RefCell<Option<Bridge>> = const { RefCell::new(None) }; }

fn publish(view: tauri::webview::PlatformWebview, n: u8, slot: u8, check: u8) {
    assert!(slot < 3 && check < 2);
    BRIDGE.with_borrow_mut(|bridge| {
        // SAFETY: COM objects stay on the WebView thread. The controller holds
        // the slot from before publishing step.txt through the done receipt.
        // JS releases the posting before done. There is only one in flight.
        unsafe {
            let b = bridge.get_or_insert_with(|| {
                let env: ICoreWebView2Environment12 = view.environment().cast().unwrap();
                Bridge {
                    ring: Source::open(),
                    web: view.controller().CoreWebView2().unwrap().cast().unwrap(),
                    shared: env.CreateSharedBuffer(LEN as u64).unwrap(),
                }
            });
            let state = &*b.ring.0.add(16 + slot as usize * 4).cast::<AtomicU32>();
            assert_eq!(state.load(Ordering::Acquire), 3);
            let mut dst = std::ptr::null_mut();
            b.shared.Buffer(&mut dst).unwrap();
            assert!(!dst.is_null());
            std::ptr::copy_nonoverlapping(b.ring.0.add(64 + slot as usize * CAP), dst, LEN);
            let json = HSTRING::from(format!("{{\"n\":{n},\"check\":{check}}}"));
            b.web
                .PostSharedBufferToScript(
                    &b.shared,
                    COREWEBVIEW2_SHARED_BUFFER_ACCESS_READ_ONLY,
                    &json,
                )
                .unwrap();
        }
    });
}

pub fn run(handle: AppHandle, w: WebviewWindow, dir: PathBuf) {
    thread::spawn(move || {
        let start = Instant::now();
        let mut last = 0;
        let step = dir.join("step.txt");
        while start.elapsed().as_secs() < 240 {
            if !dir.join("done.txt").exists() {
                if w.eval("if(window.beginFrame && !window.started) window.beginFrame(0,true,true,false,true,true);").is_err() {break}
                thread::sleep(Duration::from_millis(5));
                continue;
            }
            if let Ok(text) = fs::read_to_string(&step) {
                let fields: Vec<_> = text.split_whitespace().map(str::parse::<u8>).collect();
                if let [Ok(n), Ok(slot), Ok(check)] = fields[..] {
                    if n == 255 {
                        let _ = w.eval("window.finish();");
                        for _ in 0..400 {
                            if fs::read_to_string(dir.join("web.json"))
                                .is_ok_and(|s| s.contains(&format!("\"last\":{last},")))
                            {
                                let _ = w.with_webview(|_| BRIDGE.with_borrow_mut(|b| *b = None));
                                handle.exit(0);
                                return;
                            }
                            thread::sleep(Duration::from_millis(5));
                        }
                        break;
                    }
                    if n != last {
                        if n != last + 1 || n > 240 || slot >= 3 || check > 1 {
                            break;
                        }
                        if w.with_webview(move |v| publish(v, n, slot, check)).is_err() {
                            break;
                        }
                        last = n;
                    }
                } else {
                    break;
                }
            }
            thread::sleep(Duration::from_millis(1));
        }
        handle.exit(2);
    });
}
