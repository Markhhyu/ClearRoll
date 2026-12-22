"""Read a dedicated f32 array declaration, not hardware allocation or spill data."""
import struct
from ladder import check


def spirv(data, n, kind):
    check(kind in ("private", "shared") and type(n) is int and n in (32, 64, 96, 128, 167), "spec")
    check(len(data) >= 20 and len(data) % 4 == 0, "length")
    words = struct.unpack(f"<{len(data)//4}I", data)
    check(words[0] == 0x07230203, "header")
    pos = 5
    constants, arrays, pointers, variables, floats = {}, {}, {}, [], set()
    while pos < len(words):
        size, op = divmod(words[pos], 65536)
        check(size and pos+size <= len(words), "opcode")
        args = words[pos+1:pos+size]
        if op == 22 and len(args) == 2 and args[1] == 32:  # OpTypeFloat
            floats.add(args[0])
        elif op == 43 and len(args) == 3:  # OpConstant
            constants[args[1]] = args[2]
        elif op == 28 and len(args) == 3:  # OpTypeArray
            arrays[args[0]] = args[1:]
        elif op == 32 and len(args) == 3:  # OpTypePointer
            pointers[args[0]] = args[1:]
        elif op == 59 and len(args) >= 3:  # OpVariable
            variables.append((args[0], args[2]))
        pos += size
    found = []
    for pointer, storage in variables:
        check(pointer in pointers and pointers[pointer][0] == storage, "pointer")
        t = pointers[pointer][1]
        if t in arrays and arrays[t][0] in floats:
            found.append((storage, constants.get(arrays[t][1])))
    target = (7, n) if kind == "private" else (4, n*64)  # Function or Workgroup
    check(found.count(target) == 1, "declaration")
    return [*target, len(data)]
