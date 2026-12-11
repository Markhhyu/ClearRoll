// Prevents an additional console window on Windows in release.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    let mut args = std::env::args().skip(1);
    match args.next().as_deref() {
        Some("--agent-files") => std::process::exit(clearroll_lib::agent_files::serve()),
        Some("--agent-native") => std::process::exit(clearroll_lib::agent::run(args.collect())),
        Some("--mcp") => std::process::exit(clearroll_lib::agent::run(vec!["--mcp".into()])),
        _ => clearroll_lib::run(),
    }
}
