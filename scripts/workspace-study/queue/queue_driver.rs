//! Synthetic JSON-lines adapter for the three workspace-study builds.
//! Start with no arguments in a new, empty, private working directory.
#![allow(dead_code)]
mod agent_files;
mod files;
mod workspace;

use files::SidecarStore;
use serde_json::{Value, json};
use std::{
    env, fs,
    io::{self, BufRead, Read, Write},
    path::{Path, PathBuf},
    process::ExitCode,
    sync::Arc,
};
use workspace::Workspace;

const ROOT: &str = "fixture";
const IMAGES: [&str; 2] = ["A.NEF", "B.NEF"];
const MAX_LINE: usize = 1 << 20;
const MAX_DISK: usize = 2 << 20;
const MAX_OPS: u64 = 512;
const CONFLICT: &str = "EXTERNAL_EDIT_CONFLICT: This photo was edited by another process. Your unsaved edits are preserved; reload the photo to use the saved external edits.";
type Check<T> = Result<T, &'static str>;
type Reply = Result<Value, String>;

fn require(ok: bool) -> Check<()> {
    ok.then_some(()).ok_or("fixture invariant failed")
}

enum Command {
    Load(usize),
    Save(usize, Value, bool),
    Disk(usize),
    Reopen,
    Finish,
}

// For valid JSON every colon outside a string corresponds to one object
// member. Value discards duplicate keys, so a count mismatch is ambiguous.
fn members(v: &Value) -> usize {
    match v {
        Value::Object(m) => m.len() + m.values().map(members).sum::<usize>(),
        Value::Array(a) => a.iter().map(members).sum(),
        _ => 0,
    }
}

fn request(input: &mut impl BufRead, seq: u64) -> Check<Command> {
    let mut line = Vec::new();
    input.take((MAX_LINE + 1) as u64).read_until(b'\n', &mut line).map_err(|_| "read failed")?;
    if line.len() > MAX_LINE || line.last() != Some(&b'\n') {
        return Err("oversized or incomplete request");
    }
    let mut value: Value = serde_json::from_slice(&line).map_err(|_| "invalid JSON")?;
    let (mut quoted, mut escaped, mut count) = (false, false, 0usize);
    for byte in line {
        if escaped {
            escaped = false;
        } else if quoted && byte == b'\\' {
            escaped = true;
        } else if byte == b'"' {
            quoted = !quoted;
        } else if !quoted && byte == b':' {
            count += 1;
        }
    }
    if count != members(&value) || value["seq"].as_u64() != Some(seq) {
        return Err("duplicate key or invalid sequence");
    }
    let fields = value.as_object_mut().ok_or("invalid request")?;
    fields.remove("seq");
    let op = fields.remove("op").ok_or("missing operation")?;
    let command = match op.as_str() {
        Some("reopen") => Command::Reopen,
        Some("finish") => Command::Finish,
        Some(name @ ("load" | "save" | "disk")) => {
            let image = fields.remove("image").ok_or("missing image")?;
            let i = IMAGES.iter().position(|s| image.as_str() == Some(*s)).ok_or("invalid image")?;
            match name {
                "load" => Command::Load(i),
                "disk" => Command::Disk(i),
                _ => {
                    let sidecar = fields.remove("sidecar").filter(Value::is_object).ok_or("invalid sidecar")?;
                    let with_token = match fields.remove("withToken") {
                        None => false,
                        Some(Value::Bool(b)) => b,
                        _ => return Err("invalid withToken"),
                    };
                    Command::Save(i, sidecar, with_token)
                }
            }
        }
        _ => return Err("unknown operation"),
    };
    if !fields.is_empty() || (seq == MAX_OPS && !matches!(command, Command::Finish)) {
        return Err("unexpected field or operation limit");
    }
    Ok(command)
}

// Bound pretty-print expansion before calling the production writer.
struct Limited(Vec<u8>);
impl Write for Limited {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        if data.len() > MAX_DISK - self.0.len() {
            return Err(io::Error::other("document limit"));
        }
        self.0.extend_from_slice(data);
        Ok(data.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

fn plain(path: &Path, directory: bool) -> Check<()> {
    let m = fs::symlink_metadata(path).map_err(|_| "missing fixture entry")?;
    require(if directory { m.is_dir() } else { m.is_file() })?;
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        require(m.file_attributes() & 0x400 == 0)?;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        require(directory || m.nlink() == 1)?;
    }
    Ok(())
}

fn entries(path: &Path, expected: usize) -> Check<()> {
    plain(path, true)?;
    let mut it = fs::read_dir(path).map_err(|_| "directory check failed")?;
    for _ in 0..expected {
        require(matches!(it.next(), Some(Ok(_))))?;
    }
    require(it.next().is_none())
}

fn bytes(path: &Path, limit: usize) -> Check<Vec<u8>> {
    plain(path, false)?;
    let mut data = Vec::new();
    fs::File::open(path).map_err(|_| "fixture open failed")?
        .take((limit + 1) as u64).read_to_end(&mut data).map_err(|_| "fixture read failed")?;
    require(data.len() <= limit)?;
    Ok(data)
}

struct Fixture {
    images: [PathBuf; 2],
    store: SidecarStore,
    workspace: Arc<Workspace>,
    expected: [Option<Vec<u8>>; 2],
}

impl Fixture {
    fn start() -> Check<Self> {
        require(env::args_os().len() == 1)?;
        entries(Path::new("."), 0)?;
        let home = Path::new(ROOT);
        let store = SidecarStore { dir: home.join("records") };
        fs::create_dir(home).map_err(|_| "fixture creation failed")?;
        fs::create_dir(&store.dir).map_err(|_| "store creation failed")?;
        let images = IMAGES.map(|name| home.join(name));
        for (image, name) in images.iter().zip(IMAGES) {
            fs::File::create_new(image).and_then(|mut f| f.write_all(name.as_bytes()))
                .map_err(|_| "image creation failed")?;
        }
        let workspace = Workspace::new(home.to_owned());
        drop(workspace.enter().map_err(|_| "initial lease failed")?);
        let fixture = Self { images, store, workspace, expected: [None, None] };
        fixture.verify()?;
        Ok(fixture)
    }

    fn disk(&self, i: usize) -> Check<Value> {
        let path = self.store.path_for(&self.images[i]);
        require(path.is_relative() && path.parent() == Some(self.store.dir.as_path()))?;
        let Some(expected) = &self.expected[i] else {
            require(matches!(fs::symlink_metadata(&path), Err(e) if e.kind() == io::ErrorKind::NotFound))?;
            return Ok(Value::Null);
        };
        let raw = bytes(&path, MAX_DISK)?;
        require(&raw == expected)?;
        let v: Value = serde_json::from_slice(&raw).map_err(|_| "invalid disk JSON")?;
        require(v.is_object() && v.get("_spkRevision").is_none()
            && v["source"] == files::identity(&self.images[i]))?;
        Ok(v)
    }

    fn verify(&self) -> Check<()> {
        let root = Path::new(ROOT);
        entries(Path::new("."), 1)?;
        entries(root, 4)?;
        entries(&root.join("Agents"), 1)?;
        entries(&self.store.dir, self.expected.iter().flatten().count())?;
        require(bytes(&root.join("Agents/workspace.lock"), 0)?.is_empty())?;
        for (i, image) in self.images.iter().enumerate() {
            require(bytes(image, IMAGES[i].len())? == IMAGES[i].as_bytes())?;
            self.disk(i)?;
        }
        drop(agent_files::acquire(root).map_err(|_| "lease not released")?);
        Ok(())
    }

    fn public(&self, i: usize, mut value: Value) -> Check<Value> {
        if !value.is_null() {
            require(value["source"] == files::identity(&self.images[i]))?;
            // Production identity contains an absolute path and volume/file IDs.
            value["source"] = json!({"path":IMAGES[i], "size":IMAGES[i].len()});
        }
        Ok(value)
    }

    fn save(&mut self, i: usize, data: Value, with_token: bool) -> Check<Reply> {
        let image = &self.images[i];
        let key = self.store.path_for(image);
        if let Some(k) = data.pointer("/_spkRevision/key").and_then(Value::as_str) {
            require(self.images.iter().any(|img| self.store.path_for(img).to_str() == Some(k)))?;
        }
        if let Some(p) = data.pointer("/source/path") {
            require(p.as_str().is_some_and(|s| IMAGES.contains(&s)))?;
        }
        let mut expected = data.clone();
        expected.as_object_mut().ok_or("invalid document")?.remove("_spkRevision");
        expected["source"] = files::identity(image);
        let mut out = Limited(Vec::new());
        serde_json::to_writer_pretty(&mut out, &expected).map_err(|_| "document limit")?;
        let saved = match self.workspace.save(&self.store, image, &data) {
            Ok(s) => s,
            Err(e) if matches!(e.as_str(), "EXTERNAL_EDIT_CONFLICT" | CONFLICT | "Invalid sidecar revision") => {
                return Ok(Err(e));
            }
            Err(_) => return Err("unexpected storage error"),
        };
        self.expected[i] = Some(out.0);
        #[cfg(feature = "research")]
        let (path, token) = (saved.path, saved.token);
        #[cfg(not(feature = "research"))]
        let (path, token): (PathBuf, Option<Value>) = (saved, None);
        require(path == key && path.is_relative())?;
        if let Some(t) = &token {
            require(t["key"] == json!(key))?;
        }
        // Mirror lib.rs sidecar_save, including the legacy path-only reply.
        let path = path.display().to_string();
        Ok(Ok(if cfg!(feature = "research") && with_token {
            json!({"path":path, "token":token})
        } else {
            json!(path)
        }))
    }

    fn execute(&mut self, command: Command) -> Check<Reply> {
        self.verify()?;
        if matches!(command, Command::Reopen) {
            self.workspace = Workspace::new(ROOT.into());
        }
        let reply = {
            let _lease = self.workspace.enter().map_err(|_| "lease failed")?;
            match command {
                Command::Load(i) => {
                    let image = &self.images[i];
                    let v = self.workspace.load(&self.store, image)
                        .map_err(|_| "load failed")?.unwrap_or(Value::Null);
                    let mut clean = v.clone();
                    if let Some(map) = clean.as_object_mut() {
                        let t = map.remove("_spkRevision").ok_or("missing reader")?;
                        require(t["key"] == json!(self.store.path_for(image)))?;
                    }
                    require(clean == self.disk(i)?)?;
                    Ok(self.public(i, v)?)
                }
                Command::Save(i, data, with_token) => self.save(i, data, with_token)?,
                Command::Disk(i) => Ok(self.public(i, self.disk(i)?)?),
                Command::Reopen | Command::Finish => Ok(Value::Null),
            }
        };
        self.verify()?;
        Ok(reply)
    }
}

fn run(seq: &mut u64, output: &mut impl Write) -> Check<()> {
    let mut fixture = Fixture::start()?;
    let mut input = io::stdin().lock();
    loop {
        let command = request(&mut input, *seq)?;
        let finish = matches!(command, Command::Finish);
        let reply = match fixture.execute(command)? {
            Ok(value) => json!({"seq":*seq, "ok":true, "value":value}),
            Err(error) => json!({"seq":*seq, "ok":false, "error":error}),
        };
        writeln!(output, "{reply}").and_then(|_| output.flush()).map_err(|_| "write failed")?;
        if finish {
            return Ok(());
        }
        *seq += 1;
    }
}

fn main() -> ExitCode {
    // Native errors and panic diagnostics can contain absolute paths.
    std::panic::set_hook(Box::new(|_| {}));
    let mut output = io::stdout().lock();
    let mut seq = 1;
    match run(&mut seq, &mut output) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            let _ = writeln!(output, "{}", json!({"seq":seq, "ok":false, "error":error}));
            ExitCode::FAILURE
        }
    }
}
