//! Local WP-3J experiment. Only capture the popup created here, never the desktop.
use base64::prelude::*;
use std::{
    fs,
    io::{self, Write},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
use webview2_com::{Microsoft::Web::WebView2::Win32::*, *};
use windows::{
    core::{factory, w, Interface, HSTRING},
    Graphics::{
        Capture::*,
        DirectX::{Direct3D11::IDirect3DDevice, DirectXPixelFormat},
    },
    Win32::{
        Foundation::*,
        Graphics::{Direct3D::D3D_DRIVER_TYPE_HARDWARE, Direct3D11::*, Dxgi::IDXGIDevice},
        System::WinRT::{
            Direct3D11::*, Graphics::Capture::IGraphicsCaptureItemInterop, RoInitialize,
            RO_INIT_SINGLETHREADED,
        },
        UI::{HiDpi::*, WindowsAndMessaging::*},
    },
};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

fn pump(ms: u64) -> Result<()> {
    let end = Instant::now() + Duration::from_millis(ms);
    unsafe {
        let mut msg = MSG::default();
        while Instant::now() < end {
            while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
                if msg.message == WM_QUIT {
                    return Err("closed".into());
                }
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            thread::sleep(Duration::from_millis(5));
        }
    }
    Ok(())
}

fn webview(hwnd: HWND) -> Result<ICoreWebView2Controller> {
    let profile = std::env::current_dir()?.join("webview");
    fs::create_dir(&profile)?;
    let (tx, rx) = mpsc::channel();
    CreateCoreWebView2EnvironmentCompletedHandler::wait_for_async_operation(
        Box::new(move |handler| unsafe {
            CreateCoreWebView2EnvironmentWithOptions(
                None,
                &HSTRING::from(profile.as_os_str()),
                None,
                &handler,
            )
            .map_err(Into::into)
        }),
        Box::new(move |status, value| {
            status?;
            tx.send(value)
                .map_err(|_| windows::core::Error::from(E_FAIL))
        }),
    )?;
    let env = rx.recv()?.ok_or("no WebView2 environment")?;
    let (tx, rx) = mpsc::channel();
    CreateCoreWebView2ControllerCompletedHandler::wait_for_async_operation(
        Box::new(move |handler| unsafe {
            env.CreateCoreWebView2Controller(hwnd, &handler)
                .map_err(Into::into)
        }),
        Box::new(move |status, value| {
            status?;
            tx.send(value)
                .map_err(|_| windows::core::Error::from(E_FAIL))
        }),
    )?;
    rx.recv()?.ok_or_else(|| "no WebView2 controller".into())
}

// WGC supplies scRGB half floats. A conventional 8-bit screenshot loses values above white.
fn capture(hwnd: HWND, width: i32, height: i32) -> Result<()> {
    unsafe {
        let factory: IGraphicsCaptureItemInterop = factory::<GraphicsCaptureItem, _>()?;
        let item: GraphicsCaptureItem = factory.CreateForWindow(hwnd)?;
        let size = item.Size()?;
        if (size.Width, size.Height) != (width, height) {
            return Err("unexpected window size".into());
        }
        let (mut device, mut context) = (None, None);
        D3D11CreateDevice(
            None,
            D3D_DRIVER_TYPE_HARDWARE,
            HMODULE::default(),
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            None,
            D3D11_SDK_VERSION,
            Some(&mut device),
            None,
            Some(&mut context),
        )?;
        let device = device.ok_or("no D3D device")?;
        let context = context.ok_or("no D3D context")?;
        let dxgi: IDXGIDevice = device.cast()?;
        let direct: IDirect3DDevice = CreateDirect3D11DeviceFromDXGIDevice(&dxgi)?.cast()?;
        let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
            &direct,
            DirectXPixelFormat::R16G16B16A16Float,
            2,
            size,
        )?;
        let session = pool.CreateCaptureSession(&item)?;
        session.SetIsCursorCaptureEnabled(false)?;
        session.StartCapture()?;
        let end = Instant::now() + Duration::from_secs(4);
        let frame = loop {
            pump(40)?;
            if let Ok(frame) = pool.TryGetNextFrame() {
                break frame;
            }
            if Instant::now() > end {
                return Err("no window frame".into());
            }
        };
        let access: IDirect3DDxgiInterfaceAccess = frame.Surface()?.cast()?;
        let src: ID3D11Texture2D = access.GetInterface()?;
        let mut desc = D3D11_TEXTURE2D_DESC::default();
        src.GetDesc(&mut desc);
        if (desc.Width, desc.Height) != (width as u32, height as u32)
            || desc.Format != windows::Win32::Graphics::Dxgi::Common::DXGI_FORMAT_R16G16B16A16_FLOAT
        {
            return Err("unexpected frame".into());
        }
        desc.Usage = D3D11_USAGE_STAGING;
        desc.BindFlags = 0;
        desc.MiscFlags = 0;
        desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ.0 as u32;
        let mut dst = None;
        device.CreateTexture2D(&desc, None, Some(&mut dst))?;
        let dst = dst.ok_or("no readback texture")?;
        context.CopyResource(&dst, &src);
        // The texture format and extent above determine the length of each row.
        let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
        context.Map(&dst, 0, D3D11_MAP_READ, 0, Some(&mut mapped))?;
        if mapped.pData.is_null() || (mapped.RowPitch as usize) < width as usize * 8 {
            return Err("bad mapped pitch".into());
        }
        let mut output = io::stdout().lock();
        for y in 0..height as usize {
            let row = mapped.pData.cast::<u8>().add(y * mapped.RowPitch as usize);
            output.write_all(std::slice::from_raw_parts(row, width as usize * 8))?;
        }
        context.Unmap(&dst, 0);
        frame.Close()?;
        session.Close()?;
        pool.Close()?;
    }
    Ok(())
}

fn jpeg_page(w: i32, h: i32) -> Result<String> {
    let left = BASE64_STANDARD.encode(fs::read("base.jpg")?);
    let right = BASE64_STANDARD.encode(fs::read("pair.jpg")?);
    Ok(format!(
        r#"<!doctype html><style>
    body{{margin:0;background:black}}header{{display:flex;height:32px}}
    i{{flex:1}}i:first-child{{background:white}}i:nth-child(2){{background:#808080}}
    @media (dynamic-range: high){{i:nth-child(3){{background:white}}}}
    main{{display:flex}}img{{flex:none;width:{w}px;height:{h}px;vertical-align:top}}</style>
    <header><i></i><i></i><i></i><i id="ready"></i></header>
    <main><img src="data:image/jpeg;base64,{left}"><img src="data:image/jpeg;base64,{right}"></main>
    <script>
    document.body.style.zoom=1/devicePixelRatio;
    Promise.all(Array.from(document.images, im=>im.decode())).then(()=>{{
      if(Array.from(document.images).every(im=>im.naturalWidth=={w} && im.naturalHeight=={h})){{
         document.querySelector('#ready').style.background='white';
         requestAnimationFrame(()=>requestAnimationFrame(()=>chrome.webview.postMessage('ready')));
      }}
    }});
    </script>"#
    ))
}

// WebGPU requires a secure context. Use a local page generated from a fixed
// template and bounded binary inputs in the disposable working directory.
fn linear_page(w: i32, h: i32) -> Result<String> {
    let mut page = include_str!("linear.html")
        .replace("__WIDTH__", &w.to_string())
        .replace("__HEIGHT__", &h.to_string());
    let pixels = (w * h) as usize;
    for (token, name, size) in [
        ("__PREVIEW__", "preview.bin", pixels * 8),
        ("__PRINT__", "print.bin", pixels * 12),
        ("__PARAMS__", "params.bin", 11 * 4),
    ] {
        if fs::metadata(name)?.len() != size as u64 {
            return Err("unexpected linear input length".into());
        }
        page = page.replace(token, &BASE64_STANDARD.encode(fs::read(name)?));
    }
    let path = std::env::current_dir()?.join("linear.html");
    fs::File::create_new(&path)?.write_all(page.as_bytes())?;
    let local = path
        .to_str()
        .ok_or("invalid window directory")?
        .replace('\\', "/");
    if local.as_bytes().get(1) != Some(&b':') {
        return Err("expected a local drive".into());
    }
    Ok(format!(
        "file:///{}",
        local
            .replace('%', "%25")
            .replace('#', "%23")
            .replace(' ', "%20")
    ))
}

fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let w: i32 = args.next().ok_or("width")?.parse()?;
    let h: i32 = args.next().ok_or("height")?.parse()?;
    if !(96..=512).contains(&w) || !(64..=512).contains(&h) {
        return Err("fixture size".into());
    }
    let (width, height) = (2 * w, h + 32);
    let linear = match args.next().as_deref() {
        None => false,
        Some("--linear") => true,
        _ => return Err("unexpected mode".into()),
    };
    unsafe {
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)?;
        RoInitialize(RO_INIT_SINGLETHREADED)?;
        let hwnd = CreateWindowExW(
            WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
            w!("STATIC"),
            w!("ClearRoll HDR test"),
            WS_POPUP,
            32,
            32,
            width,
            height,
            None,
            None,
            None,
            None,
        )?;
        let controller = webview(hwnd)?;
        controller.SetBounds(RECT {
            left: 0,
            top: 0,
            right: width,
            bottom: height,
        })?;
        controller.SetIsVisible(true)?;
        let view = controller.CoreWebView2()?;
        let (tx, rx) = mpsc::channel();
        let mut token = 0;
        view.add_WebMessageReceived(
            &WebMessageReceivedEventHandler::create(Box::new(move |_, _| {
                let _ = tx.send(());
                Ok(())
            })),
            &mut token,
        )?;
        if linear {
            view.Navigate(&HSTRING::from(linear_page(w, h)?))?;
        } else {
            view.NavigateToString(&HSTRING::from(jpeg_page(w, h)?))?;
        }
        let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        let end = Instant::now() + Duration::from_secs(8);
        while rx.try_recv().is_err() {
            if Instant::now() > end {
                return Err("display probe timeout".into());
            }
            pump(15)?;
        }
        view.remove_WebMessageReceived(token)?;
        pump(100)?;
        let result = capture(hwnd, width, height);
        controller.Close()?;
        DestroyWindow(hwnd)?;
        result
    }
}
