"""Prepare a temporary Rust entry point from the checked-in desktop validator.

Only the profile filename and document validators are extracted. No pack
installation, registry mutation, license or manifest approval takes place.
"""

from pathlib import Path

from cache_fixture import require

ENTRY = r"""
    pub fn inspect(path:&str,raw:&[u8])->Result<(),String>{
        let v:Value=serde_json::from_slice(raw).map_err(|_|"invalid JSON")?;
        validate_profile(&v,&stock_id_of(path).ok_or("filename")?)
    }
}
fn main(){
    let mut args=std::env::args().skip(1);
    let name=args.next().unwrap();
    let raw=std::fs::read(args.next().unwrap()).unwrap();
    assert!(args.next().is_none());
    match checks::inspect(&name,&raw) {
        Ok(())=>println!("valid"),
        Err(reason)=>println!("rejected {}",reason),
    }
}
"""


def extract(path: Path):
    text = path.read_text(encoding="utf8")

    def part(start, end):
        require(text.count(start) == text.count(end) == 1, "validator offsets")
        i = text.index(start)
        j = text.index(end, i)
        return text[i:j]

    fields = part("pub(super) fn text<'a>", "fn safe_segment(")
    validate = part("pub(super) fn stock_id_of(", "pub(super) fn validate_watermark(")
    for symbol in (
        "fn required_text",
        "fn stock_id_of",
        "fn numeric_array",
        "fn matrix",
        "fn validate_profile",
    ):
        require((fields + validate).count(symbol) == 1, "method")
    require(
        'value["data"]' in validate
        and "matches!(v.as_str()" in validate
        and "validate_profile(&value, &stock_id_of(path)" in text,
        "path drift",
    )
    return "mod checks {\n    use serde_json::Value;\n" + fields + validate + ENTRY
