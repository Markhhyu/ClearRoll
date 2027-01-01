"""Compile the original CPU request fragments against synthetic host records."""
import hashlib
from pathlib import Path
import sys

ENGINE = Path(__file__).resolve().parents[4]
PINS = {
    "host/session_handlers.cpp":"d8b269c22b86b319f6ae7f82f3f0726f165e2f431944a40c5ae351fad7d77d7e",
    "host/export_handlers.cpp":"de9eb71ee6de832d8b497e0a7be62046301729f3b5e27044128781320532f2a3",
    "src/pipeline/pipeline.cpp":"cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00",
    "tests/imaging_next/camera/r49/identity.cpp":
        "b5f403d27ffdc9b28d90ced92218a2c3c033673b8ca79dfe5e92e97f6d8706d3",
}


def sources():
    out = []
    for path,pin in PINS.items():
        content = (ENGINE/path).read_bytes()
        if hashlib.sha256(content).hexdigest() != pin:
            raise ValueError(path)
        out.append(content.decode("utf8"))
    return out


def between(text, start, stop):
    if text.count(start) != 1:
        raise ValueError(start)
    i = text.index(start)
    return text[i:text.index(stop,i)]


def fragments():
    session,export,pipeline,old = sources()
    op = between(session,"std::string delta_with_hint = delta;",
                 "spk_session* handle = engine_open_staged(host, staged, delta_with_hint")
    ex = between(export,'const Json& params = item.q.params.at("params");',
                 "spk_session* handle = engine_open_staged(host, item.staged, delta")
    select = between(pipeline,"std::string ssf_id;","if (!ssf_id.empty()")
    strict = between(old,"std::string lower(","Json identify(")
    if session.count("engine_open_staged(host, staged, params.dump(),") != 1:
        raise ValueError("reopen path")
    return f"""
{strict}
std::string original_open(const StagedDecode& staged, const std::string& delta) {{
    {op}
    return delta_with_hint;
}}
std::string original_export(const Item& item) {{
    {ex}
    return delta;
}}
std::string original_id(const Params& params_) {{
    {select}
    return ssf_id;
}}
"""


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(fragments(),encoding="utf8",newline="\n")
