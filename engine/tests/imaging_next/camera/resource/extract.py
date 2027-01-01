"""Keep the original CPU setup statements, ending before the device matrix upload."""
from hashlib import sha256
from pathlib import Path
import sys


def pinned(path, digest):
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"Review changed source: {path.name}")
    return data.decode()


def extract(engine):
    host = pinned(engine / "src/core/digital_intermediate.cpp",
           "cf23e5dd5689aa3ebe6dcbfedb73c0597b461cd6d47abc7d6c40ceb81031d946")
    start = host.index("struct FilmHost {")
    end = host.index("\n};", start) + 3
    Path(sys.argv[2]).with_name("film.inc").write_text(host[start:end], encoding="utf8")
    src = pinned(engine / "src/pipeline/pipeline.cpp",
                 "cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00")
    start = src.index("    if (!film_sensitivity(")
    stop = src.index("        baked_.tc_b_matrix = gpu_->", start)
    code = src[start:stop]
    # Keep the LUT on the host. No dummy GPU and no device upload.
    lo = code.index("        baked_.tc_lut = gpu_->")
    hi = code.index("        tc_lut_host_ = *lut;", lo)
    code = code[:lo] + code[hi:]
    code = code.replace("        std::string ssf_id;", "        base = m; std::string ssf_id;")
    code = code.replace("            Mat3 m_ssf;", "            ++calls; Mat3 m_ssf;")
    code = code.replace("            m = m * m_ssf;", "            adaptation = m_ssf; ++products; m = m * m_ssf;")
    return code + "        selected = ssf_id; out_row.assign(row, row+9);\n    }\n"


if __name__ == "__main__":
    Path(sys.argv[2]).write_text(extract(Path(sys.argv[1])), encoding="utf8")
