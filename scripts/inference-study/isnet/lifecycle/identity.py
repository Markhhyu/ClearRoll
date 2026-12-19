"""Windows x64 only: join a unique Vulkan physical device to DXGI and PDH locally."""
import ctypes as c
from pathlib import Path
import os

U, P = c.c_uint32, c.c_void_p


class Application(c.Structure):
    _fields_ = [("kind", U),("next", P),("app", P),("version", U),
                ("engine",P),("revision",U),("api",U)]


class Create(c.Structure):
    _fields_ = [("kind",U),("next",P),("flags",U),("app",c.POINTER(Application)),
                ("layers",U),("layerNames",P),("extensions",U),("extensionNames",P)]


class Identity(c.Structure):
    _fields_ = [("kind",U),("next",P),("uuids",c.c_ubyte*32),
                ("luid",c.c_ubyte*8),("nodes",U),("valid",U)]


class Properties(c.Structure):
    # VkPhysicalDeviceProperties2. Use only the prefix; reserve space for limits.
    _fields_ = [("kind",U),("next",c.POINTER(Identity)),("api",U),("driver",U),
                ("vendor",U),("device",U),("type",U),("name",c.c_char*256),
                ("rest",c.c_uint64*512)]


def check(ok):
    if not ok:
        raise ValueError("adapter-identity")


def devices():
    check(c.sizeof(P)==8 and os.name=="nt")
    vk=c.WinDLL(str(Path(os.environ["SYSTEMROOT"])/"System32/vulkan-1.dll"))
    create=vk.vkCreateInstance
    create.argtypes=[c.POINTER(Create), P, c.POINTER(P)]
    destroy=vk.vkDestroyInstance
    destroy.argtypes=[P,P]
    destroy.restype=None
    enum=vk.vkEnumeratePhysicalDevices
    enum.argtypes=[P,c.POINTER(U),c.POINTER(P)]
    query=vk.vkGetPhysicalDeviceProperties2
    query.argtypes=[P,c.POINTER(Properties)]
    query.restype=None
    app=Application(api=(1<<22)|(2<<12))
    req=Create(kind=1,app=c.pointer(app))
    instance=P()
    check(create(c.byref(req),None,c.byref(instance))==0)
    try:
        count=U()
        check(enum(instance,c.byref(count),None)==0 and 0<count.value<=64)
        items=(P*count.value)()
        check(enum(instance,c.byref(count),items)==0)
        result={}
        for physical in items:
            identity=Identity(kind=1000071004)
            props=Properties(kind=1000059001,next=c.pointer(identity))
            query(physical,c.byref(props))
            name=props.name.decode("utf8")
            result.setdefault(name,[]).append((props.type,props.vendor,bool(identity.valid),
                                                int.from_bytes(identity.luid,"little")))
        return result
    finally:
        destroy(instance,None)


def adapter(table,name):
    (kind,vendor,valid,luid),=table[name]
    check(kind==2 and vendor!=0x1414 and valid and luid!=0)
    return luid


def confirm(events):
    seen=0
    for e in events:
        if "memOk" in e:
            check(e["memOk"] and e["luidMatch"] is True and e["memBudget"]>0)
            seen+=1
    check(seen>0)


def capacity(table):
    """DXGI adapter zero. Return only capacity after a local LUID comparison."""
    from uuid import UUID

    class Desc(c.Structure):
        _fields_ = [("name", c.c_wchar*128), ("ids", U*4),
                    ("local", c.c_size_t), ("dedicated", c.c_size_t),
                    ("shared", c.c_size_t), ("luid", c.c_uint64)]

    def method(obj, index, result, *types):
        vtable = c.cast(obj, c.POINTER(c.POINTER(P)))[0]
        return c.WINFUNCTYPE(result, P, *types)(vtable[index])

    check(c.sizeof(P)==8 and os.name=="nt" and c.sizeof(Desc)==304)
    dxgi=c.WinDLL(str(Path(os.environ["SYSTEMROOT"])/"System32/dxgi.dll"))
    guid=UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le
    factory, device = P(), P()
    create=dxgi.CreateDXGIFactory1
    create.argtypes=[P,c.POINTER(P)]
    check(create(guid,c.byref(factory))==0)
    try:
        # IDXGIFactory::EnumAdapters and IDXGIAdapter::GetDesc.
        check(method(factory,7,c.c_long,U,c.POINTER(P))(factory,0,c.byref(device))==0)
        try:
            desc=Desc()
            check(method(device,8,c.c_long,c.POINTER(Desc))(device,c.byref(desc))==0)
            matches=[r for name in table for r in table[name] if r[3]==desc.luid]
            check(len(matches)==1 and matches[0][0]==2 and matches[0][2] and desc.local>0)
            return desc.local/(1<<20)
        finally:
            method(device,2,U)(device)
    finally:
        method(factory,2,U)(factory)
