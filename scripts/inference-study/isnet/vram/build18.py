"""Offline source preparation and SPIR-V checks, with no compiler or device entry."""
import struct

from ladder import check


def adapt(text):
    """Reuse DIR-17's chunked CPU math and restart modes at the two fixed geometries."""
    start = "constexpr uint32_t kCpu17TileX"
    end = "enum class Cpu17Mode"
    check(text.count(start)==text.count(end)==1 and text.index(start)<text.index(end),"anchor")
    geometry = """constexpr uint32_t kCpu17TileX = 12u;
constexpr uint32_t kCpu17TileCount = 2u;
constexpr uint32_t kCpu17Tiers[kCpu17TileCount][2] = {{37u,341u},{512u,512u}};

"""
    text = text[:text.index(start)]+geometry+text[text.index(end):]
    before = """if (tile_arg == "128") {
            tile_y = 128u;
        } else if (tile_arg == "167") {
            tile_y = 167u;"""
    check(text.count(before)==1,"tile option")
    return text.replace(before,'if (tile_arg == "85") {\n            tile_y = 85u;').replace("128|167","85")


def shader(blob):
    """Check the instruction stream shape and bindings, not instruction semantics."""
    check(len(blob)>=20 and len(blob)%4==0,"binary")
    words = struct.unpack(f"<{len(blob)//4}I",blob)
    check(words[0]==0x07230203 and words[1]<=0x10300,"SPIR-V")
    pos = 5
    bindings = []
    fixed = fma = precise = 0
    while pos<len(words):
        size,code = divmod(words[pos],65536)
        check(size>=1 and pos+size<=len(words),"instruction")
        row = words[pos+1:pos+size]
        if code==16 and row[1:]==(17,64,1,1):
            fixed += 1
        if code==71 and row[1]==33:
            bindings.append(row[2])
        if code==71 and row[1]==42:
            precise += 1
        if code==12 and row[3]==50:
            fma += 1
        pos += size
    check(fixed==1 and sorted(bindings)==[0,1,2,3] and precise>0 and fma>0,"shader contract")
    return dict(words=len(words),noContraction=precise,fma=fma)
