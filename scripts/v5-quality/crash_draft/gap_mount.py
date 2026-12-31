"""W16. Add timing taps to a disposable, pinned W14 desktop only."""
from pathlib import Path
import subprocess
import sys

from refresh_mount import attach, HERE, PIN, CANVAS

TAP = """
function gapMark(key: string, value?: unknown, size?: number) {
  (globalThis as unknown as {__gapMark?: (key: string, value?: unknown, size?: number) => void})
    .__gapMark?.(key,value,size);
}
"""
LIB = "desktop/src-tauri/src/lib.rs"
RPC = """    let reply = state.host.request(&method, params, Vec::new(), timeout_of(timeout_ms), lease).await;
    Ok(reply_bytes(reply, &state.frame_transport, &method, &req_params))"""
TRACE = """    let w16 = std::time::Instant::now();
    let reply = state.host.request(&method, params, Vec::new(), timeout_of(timeout_ms), lease).await;
    let rpc = w16.elapsed().as_micros();
    let meta = reply.as_ref().ok().map(|(h, p)| (h["id"].as_u64().unwrap_or_default(), p.len()));
    let result = reply_bytes(reply, &state.frame_transport, &method, &req_params);
    if matches!(method.as_str(), "render_view" | "render_linear_print" | "prepare_linear_view") {
        if let Some((id, bytes)) = meta {
            let revision = req_params["generation"].as_u64().unwrap_or_default();
            eprintln!("W16rpc {method} {revision} {id} {bytes} {rpc} {}", w16.elapsed().as_micros());
        }
    }
    Ok(result)"""
FRAME = """    let mut payload = vec![0u8; p as usize];
    r.read_exact(&mut payload).await?;"""

# Same complete host request in both arms. Compare the actual materialized
# payload, not a generation or a grade. Never skip the new request or its guards.
TAKE = """            let id = request.uri().path().trim_start_matches('/').parse::<u64>().ok();"""
COMPARE = """            let t = std::time::Instant::now();
""" + TAKE
MATCH = """            let take_us = t.elapsed().as_micros();
            let mut same = false;
            let mut prior = 0;
            let mut payload = payload;
            if let (Some(id), Some(buf), Some(q)) = (id,payload.as_mut(),request.uri().query()) {
                if q.starts_with("w16") && test_data_root().is_some() {
                    static LAST: std::sync::Mutex<Option<(u64, Vec<u8>)>> = std::sync::Mutex::new(None);
                    let mut last = LAST.lock().unwrap();
                    if q == "w16seed" {
                        *last = Some((id,buf.clone()));
                    } else if let Some((policy,key)) = q.split_once('=') {
                        prior = key.parse::<u64>().unwrap_or_default();
                        same = last.as_ref().is_some_and(|(key,saved)| prior == *key && saved == buf);
                        if same && policy == "w16reuse" {
                            *buf = vec![71];
                        }
                    }
                }
            }
            if let (Some(id),Some(buf)) = (id,payload.as_ref()) {
                eprintln!("W16take {id} {take_us} {} {prior} {same} {}", t.elapsed().as_micros(), buf.len());
            }
            match payload {
                Some(bytes) => tauri::http::Response::builder()"""
FETCH = """    const w = globalThis as unknown as { __gapPolicy?: 'full' | 'reuse' };
    const last = gapSeed;
    const policy = method === 'render_linear_print' ? w.__gapPolicy ?? 'seed' : undefined;
    const suffix = !policy ? '' : policy === 'seed' ? '?w16seed' : '?w16'+policy+'='+(last?.id ?? 0);
    const res = await fetch(resolveFrameUrl(String(h._frame_id)) + suffix);"""
BODY = """    let bytes = new Uint8Array(await res.arrayBuffer());
    gapMark('bytes:'+method,h._frame_id,bytes.byteLength);
    if (policy === 'seed') {
      gapSeed = {id:h._frame_id, bytes:bytes.slice()};
    } else if (policy && bytes.length === 1) {
      if (policy !== 'reuse' || !last || bytes[0] !== 71) throw Error('missing exact print');
      bytes = last.bytes.slice();
      gapMark('reused',last.id,bytes.byteLength);
    }"""

EDITS = {
    LIB: [(RPC, TRACE), (TAKE, COMPARE),
          ('            match payload {\n                Some(bytes) => tauri::http::Response::builder()', MATCH),
          ('let h = json!({"ok": true, "result": header["result"], "_frame_id": id});',
           'eprintln!("W16id {id} {}",header["id"]);\n                let h = json!({"ok": true, "result": header["result"], "_frame_id": id});')],
    "desktop/src-tauri/src/framing.rs": [
        (FRAME, "    let body = std::time::Instant::now();\n" + FRAME +
         "\n    let body_us = body.elapsed().as_micros();"),
        ("    Ok(Some((header, payload)))", """    if let Some(id) = header["id"].as_u64() {
        eprintln!("W16body {id} {p} {body_us} {}", header.get("_shm").is_some());
    }
    Ok(Some((header, payload)))"""),
    ],
    "desktop/src/host/tauriTransport.ts": [
        ("      const buf = await invoke<ArrayBuffer>('host_request', { method, params, timeoutMs: opts.timeoutMs });\n"
         "      return unpackHostReply(method, buf);",
         """      gapMark('call:'+method,params?.generation);
      const buf = await invoke<ArrayBuffer>('host_request', { method, params, timeoutMs: opts.timeoutMs });
      gapMark('header:'+method,params?.generation,buf.byteLength);
      const reply = await unpackHostReply(method, buf);
      gapMark('return:'+method,params?.generation,reply.payload.byteLength);
      return reply;"""),
    ],
    "desktop/src/host/frameReply.ts": [
        ("interface TauriInternalsLike {", "let gapSeed: {id:number; bytes:Uint8Array<ArrayBuffer>} | undefined;\ninterface TauriInternalsLike {"),
        ("    const res = await fetch(resolveFrameUrl(String(h._frame_id)));",
         """    gapMark('fetch:'+method,h._frame_id);
""" + FETCH + """
    gapMark('response:'+method,h._frame_id);"""),
        ("    const bytes = new Uint8Array(await res.arrayBuffer());",BODY),
    ],
    CANVAS: [
        ("      void host.prepareLinearPreview!", "      gapMark('prepare',request.options.generation);\n      void host.prepareLinearPreview!"),
        ("        const prepared = await renderer.prepareLinearPreview!", "        gapMark('gpu',request.options.generation);\n        const prepared = await renderer.prepareLinearPreview!"),
        ("        unregister = registerLinearViewport(", "        gapMark('register',request.options.generation);\n        unregister = registerLinearViewport("),
    ],
    "desktop/src/canvas/linearPreview.ts": [
        ("      result = new LinearPreview(device, input, table, extended);",
         """      gapMark('allocate');
      result = new LinearPreview(device, input, table, extended);
      gapMark('allocated');"""),
        ("      if (typeof value !== 'number') device.queue.writeBuffer(gpu, 0, value);",
         """      if (typeof value !== 'number') {
        gapMark('write',size);
        device.queue.writeBuffer(gpu, 0, value);
        gapMark('wrote',size);
      }"""),
        ("    const error = validation ?? memory;", "    gapMark('validated');\n    const error = validation ?? memory;"),
    ],
}


def instrument(dest):
    root = dest.resolve(strict=True)
    attach(root)
    for name, edits in EDITS.items():
        file = (root / name).resolve(strict=True)
        assert file.is_relative_to(root)
        text = file.read_text(encoding="utf8")
        if name not in (LIB, CANVAS):
            assert text == subprocess.check_output(["git","show",PIN+":"+name],cwd=HERE).decode()
        for a,b in edits:
            if text.count(a) != 1:
                raise ValueError((name,a,text.count(a)))
            text = text.replace(a,b)
        file.write_text(text + (TAP if name.endswith((".ts",".tsx")) else ""),encoding="utf8")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("gap_mount.py LAB/product")
    instrument(Path(sys.argv[1]))
