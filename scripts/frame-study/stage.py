"""Prepare an isolated desktop measurement build. Never edit the checkout."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def stage(dest, candidate):
    dest = dest.resolve()
    if dest == ROOT or ROOT in dest.parents:
        raise ValueError("use a new directory outside the checkout")
    dist = ROOT / "desktop/dist"
    if not (dist / "index.html").is_file():
        raise ValueError("build desktop/dist first")
    dest.mkdir(parents=True, exist_ok=False)
    files = subprocess.check_output([
        "git", "ls-files", "-z", "desktop/src-tauri", "desktop/agent",
        "assets/FilmStocks/StockCatalog.json", "engine/resources/io/sRGB.icc",
        "engine/resources/profiles/kodak_gold_200.json",
    ], cwd=ROOT).decode().split("\0")
    for name in filter(None, files):
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    shutil.copytree(dist, dest / "desktop/dist")
    src = dest / "desktop/src-tauri/src"
    lib = src / "lib.rs"
    text = lib.read_text(encoding="utf-8")

    def edit(anchor, replacement, count=1):
        nonlocal text
        if text.count(anchor) != count:
            raise ValueError(f"unexpected desktop source for {anchor}")
        text = text.replace(anchor, replacement)

    if candidate:
        shutil.copyfile(HERE / "candidate.rs", src / "candidate.rs")
        shutil.copyfile(HERE / "binding.rs", src / "binding.rs")
        edit("pub mod frame_transport;", "pub mod frame_transport;\nmod candidate;\nmod binding;")
        edit("frame_transport::FrameTransport", "candidate::CandidateTransport", 3)
    edit("let id = frames.insert_with_policy(payload, retain);", """
                let shm = payload.is_shm();
                let len = payload.len();
                let id = frames.insert_with_policy(payload, retain);
                let trace = header["result"]["trace_id"].as_str()
                    .and_then(|s| s.strip_prefix("view-"))
                    .and_then(|s| s.parse::<u64>().ok()).unwrap_or(0);
                let edge = params["long_edge"].as_u64().unwrap_or(0);
                eprintln!("F65 insert {id} {len} {shm} {retain} {trace} {edge}");""")
    anchor = "let reply = state.host.request(&method, params, Vec::new(), timeout_of(timeout_ms), lease).await;"
    edit(anchor, """
    if method == "open" || method == "open_pair" {
        static OPEN: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
        if OPEN.swap(true, std::sync::atomic::Ordering::SeqCst) || method != "open" {
            eprintln!("F65 rejected");
            return Err("single open study".into());
        }
        eprintln!("F65 open");
    }
    """ + anchor)
    edit(".and_then(|s| s.frame_transport.take(fid))", """
                    .and_then(|s| {
                        let start = std::time::Instant::now();
                        let bytes = s.frame_transport.take(fid);
                        eprintln!("F65 take {fid} {} {}", start.elapsed().as_nanos(), bytes.is_some());
                        bytes
                    })""")
    if candidate:
        edit("let id = frames.insert_with_policy(payload, retain);", """
                let Some(id) = binding::insert(frames, payload, retain, params, &header["result"]) else {
                    let h = json!({"ok":false,"error":{"code":"internal","message":"invalid study frame"}});
                    return Response::new(framing::encode(&h, &[]));
                };""")
        edit("state.frame_transport.take_retained(frame_id)",
             "binding::consume(&state.frame_transport, frame_id, &metadata)")
    leased = "payload.is_lease_backed()" if candidate else "false"
    edit("tauri::async_runtime::spawn_blocking(move || cache.store(&key, &metadata, &payload, &category))",
         """tauri::async_runtime::spawn_blocking(move || {
            let start = std::time::Instant::now();
            let result = cache.store(&key, &metadata, payload.as_slice(), &category);
            eprintln!("F65 store {frame_id} {} {} {}", start.elapsed().as_nanos(),
                      LEASED, matches!(result, Ok(true)));
            result
        })""".replace("LEASED", leased))
    lib.write_text(text, encoding="utf-8", newline="\n")
    print("lib.rs", hashlib.sha256(lib.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--candidate", action="store_true")
    args = parser.parse_args()
    stage(args.dest, args.candidate)
