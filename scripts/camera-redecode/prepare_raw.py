"""Build M and its observation-only twin in a private Actions export."""
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROBE = ROOT / "engine/tests/imaging_next/controls/camera_probe"
sys.path[:0] = [str(HERE.parent / "composition-study"), str(PROBE)]
import prepare
from prepare import files, git, put, require, save
import b1_source as b1
from b1_source import once
import camera_probe as fixture

M = "073a7ad7195c9939ae7f5f52f26ca4d997377149"
ENGINE = "engine/src/pipeline/engine.cpp"
CHANGES = (*b1.SOURCES, ENGINE)


def lab():
    root = Path(os.environ["RUNNER_TEMP"]) / "cam459"
    require(os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
            and os.environ["GITHUB_REPOSITORY"] == "Markhhyu/ClearRoll"
            and os.environ["GITHUB_EVENT_NAME"] == "pull_request"
            and os.environ["GITHUB_RUN_ATTEMPT"] == "1"
            and (root / "src").is_dir() and root.resolve() == root
            and not root.is_relative_to(ROOT), "hosted disposable export only")
    return root


def observe(src):
    # Reuse the B1 capture format and tap sites, without the old off-only guard.
    # No short input, modified match, fallback substitution or product fixes.
    header, pipe, host, engine = [(src / f).read_text() for f in CHANGES]
    header, pipe, host = b1._instrument("T", header, pipe, host)
    heading = "class Pipeline {\npublic:\n"
    header = once(header, heading, heading + "    std::string observed_id;\n    double observed_response[9]{};\n")
    pipe = once(pipe, b1.SETUP, "\n        row_major(m, b1_base_);\n")
    pipe = once(pipe, "            ++b1_applications_;",
                "            ++b1_applications_;\n            row_major(m_ssf, observed_response);")
    pipe = once(pipe, "        tc_b_host_ = m;", "        observed_id = ssf_id;\n        tc_b_host_ = m;")
    pipe = once(pipe, "    out.close();", "    write(observed_response, sizeof observed_response);\n    out.close();")
    host = once(host, '    r.set("b1", std::move(b1));',
                '    b1.set("revision", number(double(s->source_revision)));\n    r.set("b1", std::move(b1));')
    # Only write synthetic scalar/string witnesses. No addresses or paths.
    engine = "#include <atomic>\n#include <cstdlib>\n#include <fstream>\n" + engine
    engine = once(engine, "struct spk_session {", "struct spk_session {\n    unsigned observed_generation = 0;")
    engine = once(engine, "    std::string camera_model_hint;\n    if (params_delta_json",
                  "    std::string camera_model_hint;\n    bool observed_key = false;\n    if (params_delta_json")
    engine = once(engine, "                camera_model_hint = value.as_string();",
                  "                observed_key = true;\n                camera_model_hint = value.as_string();")

    def event(label, key="-1"):
        return f'''
    if (const char* sink = std::getenv("C1_ROUTE")) {{
        std::ofstream rec(sink, std::ios::app);
        rec << "{label}|" << session->observed_generation << "|" << {key}
            << "|" << session->camera_model_hint << "|" << session->params.camera.camera_model_hint
            << "|" << session->params.camera.ssf_profile << "|" << session->pipeline->observed_id
            << "|" << session->bayer.valid << "|" << session->bayer.half_size << "\\n";
    }}
'''

    start = "    if (!session->pipeline->build(session->params, error)) { g_error = error; return nullptr; }"
    engine = once(engine, start, start + """
    static std::atomic<unsigned> generations{0};
    session->observed_generation = ++generations;
""" + event("open", "int(observed_key)"))
    for anchor, name in (("    session->bayer = std::move(full);", "promote"),
                         ("    session->bayer.promotable = false;", "rebalance")):
        engine = once(engine, anchor, anchor + event(name))
    for path, text in zip(CHANGES, (header, pipe, host, engine), strict=True):
        (src / path).write_text(text)


def main():
    root = lab()
    out, src = root / "evidence", root / "src"
    require(git("-C", "../reference", "rev-parse", "HEAD").decode().strip() == M, "wrong M")
    original = files(src)
    for name in CHANGES:
        require(git("-C", "../reference", "show", M + ":" + name) == (src / name).read_bytes(), name)
    raw = fixture.fixture_bytes()[0]
    require(len(raw) == 25040 and fixture.digest(raw) ==
            "2342cb6779445b2972b8a04bd57fcf44a1857646f75656e38904efb20d811825", "F01 drift")
    put(out / "F01.dng", raw)
    observe(src)
    traced = files(src)
    require(original.keys() == traced.keys()
            and {k for k in original if original[k] != traced[k]} == set(CHANGES), "overlay scope")
    changes = {name: (src / name).read_bytes() for name in CHANGES}
    for name in CHANGES:
        (src / name).write_bytes(git("-C", "../reference", "show", M + ":" + name))
    require(files(src) == original, "inexact restore")
    for arm, manifest in (("M", original), ("T", traced)):
        if arm == "T":
            for name, data in changes.items():
                (src / name).write_bytes(data)
        build = prepare.build(root, arm, manifest)
        save(out / (arm + ".json"), build)
        print(arm, build["host"], len(build["resources"]), "resources")
        if arm == "M":
            base = build
        else:
            require(build["resources"] == base["resources"] and build["commands"] == base["commands"]
                    and build["host"] != base["host"] and build["objects"].keys() == base["objects"].keys()
                    and any(k.endswith(".spv") for k in build["resources"]), "host or resources")
    print("C1-RAW-I1 admission complete", M, flush=True)


if __name__ == "__main__":
    main()
