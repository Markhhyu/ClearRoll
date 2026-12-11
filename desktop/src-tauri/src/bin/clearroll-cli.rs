fn main() {
    std::process::exit(clearroll_lib::agent::run(std::env::args().skip(1).collect()));
}
