"""Emit a standalone C++ branch test from the pinned research transformation.

This exercises predicates with artificial handles. It never creates a GPU.
"""
from pathlib import Path
import re

import fir09
from ladder import check

ROOT = Path(__file__).resolve().parents[4]/"engine/src"


def emit():
    raw = [(ROOT/"pipeline"/name).read_text(encoding="utf8")
           for name in ("pipeline.cpp", "blur.cpp", "blur.hpp")]
    pipeline, _, _ = fir09.apply_candidate(*raw)
    gpu = (ROOT/"gpu/vulkan_gpu.cpp").read_text(encoding="utf8")
    limit = (ROOT/"core/numeric.hpp").read_text(encoding="utf8")
    check(re.search(r"kSmallSigmaMax\s*=\s*3(?:\.0+)?\s*;", limit) and
          "return sigma > 0.0 && sigma < kSmallSigmaMax;" in raw[2], "kernel crossover")
    begin = gpu.index("if (!b->persistent && b->refs == 0 && (!b->queued || !sync_dispatch_) &&")
    pool = gpu[begin:gpu.index("best = b;", begin)+9]
    branches = []
    for i in range(2):
        name = "same_single_fir_"+str(i)
        start = pipeline.index("const bool "+name)
        cond = pipeline[start:pipeline.index(";", start)+1]
        check(pipeline.count("if ("+name+")") == 1 and
              pipeline.count("blur_.mixture(raw_inter_"+str(i)+", diff_inter,") == 1, "scope")
        branches.append(cond+"\nif ("+name+" != expected) return 1;")
    return r"""
#include <algorithm>
#include <array>
#include <cstdio>
#include <memory>
#include <vector>
using std::size_t;
struct Blur { static bool is_fir(double sigma) { return sigma > 0.0 && sigma < 3.0; } };
struct Image { std::shared_ptr<int> buf; };
struct Component { double sigma[3]; };
struct Buffer { bool persistent; unsigned refs; bool queued; size_t bytes; };
int main() {
    unsigned branches=0, pools=0;
    for (int width : {6562,6563})
    for (int n : {0,1,2,4})
    for (bool alias : {true,false})
    for (int mix : {0,1,2}) {
        double s = 16.0 * width / 35000.0;
        std::vector<Component> diff_same(n, Component{{s,s,mix==1?3.0:mix==2?0.0:s}});
        Image raw_same_0{std::make_shared<int>(1)}, raw_same_1{std::make_shared<int>(2)};
        Image diff_same_0 = alias ? raw_same_0 : Image{};
        Image diff_same_1 = alias ? raw_same_1 : Image{};
        bool expected = width==6562 && n==1 && !alias && mix==0;
""" + "\n".join(branches) + r"""
        ++branches;
    }
    for (bool sync_dispatch_: {false,true})
    for (bool queued : {false,true})
    for (bool persistent : {false,true})
    for (unsigned aliases : {0u,1u,2u})
    for (int fit : {0,1,2,3}) {
        size_t bytes = 144000000;
        Buffer block{persistent,1+aliases,queued,
                     fit==0 ? bytes : fit==1 ? 2*bytes : fit==2 ? bytes-1 : 2*bytes+1};
        --block.refs;
        Buffer *b=&block, *best=nullptr;
""" + pool + r"""
        if (bool(best) != (!persistent && !aliases && !(sync_dispatch_ && queued) && fit<2))
            return 2;
        ++pools;
    }
    std::printf("branches %u pools %u\n", branches, pools);
}
"""


if __name__ == "__main__":
    print(emit())
