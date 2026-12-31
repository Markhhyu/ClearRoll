"""Run the actual W16 Rust match branch on small synthetic buffers."""
from pathlib import Path
import subprocess
import tempfile

from gap_mount import MATCH

# Stub only the URI, clock origin and presence of a test data root.
HARNESS = """
fn serve(fid:u64, query:&str, pixels:&[u8], private:bool) -> Vec<u8> {
    let t = std::time::Instant::now();
    let id = Some(fid);
    let payload = Some(pixels.to_vec());
    let test_data_root = || private.then_some(());
    struct Request<'a>(&'a str);
    impl Request<'_> {
        fn uri(&self) -> &Self { self }
        fn query(&self) -> Option<&str> { Some(self.0) }
    }
    let request = Request(query);
    MATCH_BRANCH
    payload.unwrap()
}
fn main() {
    let first = [17,21,8,43];
    let changed = [17,21,8,44];
    assert_eq!(serve(1,"w16reuse=4",&first,true),first);
    assert_eq!(serve(4,"w16seed",&first,true),first);
    assert_eq!(serve(5,"w16full=4",&first,true),first);
    assert_eq!(serve(6,"w16reuse=4",&changed,true),changed);
    assert_eq!(serve(7,"w16reuse=3",&first,true),first);
    assert_eq!(serve(8,"w16reuse=4",&first,false),first);
    assert_eq!(serve(9,"w16reuse=4",&first,true),[71]);
    assert_eq!(serve(10,"w16seed",&changed,true),changed);
    assert_eq!(serve(11,"w16reuse=4",&first,true),first);
}
"""


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        branch,_ = MATCH.split("            match payload {")
        src = root/"guard.rs"
        src.write_text(HARNESS.replace("MATCH_BRANCH",branch),encoding="utf8")
        exe = root/"guard.exe"
        subprocess.run(["rustc","--edition=2024",str(src),"-o",str(exe)],cwd=root,check=True)
        subprocess.run([str(exe)],cwd=root,check=True)
        print("9 synthetic checks of W16 matching passed")
