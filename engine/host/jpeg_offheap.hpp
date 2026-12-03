// jpeg_offheap.hpp -- libjpeg allocations that do not stick to the CRT heap.
//
// A full-frame thumbnail (`SPEKTRALAB_THUMB_JPEG=full` or `stb`) of a ~50 MB
// JPEG asked the process heap for a few hundred megabytes and then freed
// them. On the owner's Windows machine the next RAW decode in that same
// process then took 1447 ms (full) or 3814 ms (stb) instead of 624 ms. The
// scaled default never built that buffer and did not slow the decode, so the
// residue is the heap, not the decoder. libjpeg-turbo's own manager calls
// malloc directly from its .c file; replacing one function pointer does not
// catch those. This manager is the one libjpeg calls through `cinfo->mem`,
// and every block large enough for host_image_alloc to notice is released
// with VirtualFree/munmap rather than left on the CRT free list.
#pragma once

#include "platform.hpp"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <jpeglib.h>

namespace spkhost {

namespace {

struct JpegLarge {
    JpegLarge* next;
    void* base;
};

struct alignas(32) JpegChunk {
    JpegChunk* next;
    void* base;
    size_t used;
    size_t cap;
};

struct JpegVirt {
    bool live;
    bool samples;
    int pool;
    boolean pre_zero;
    JDIMENSION per_row;
    JDIMENSION rows;
    JSAMPARRAY srows;
    JBLOCKARRAY brows;
};

struct JpegOffheap {
    jpeg_memory_mgr pub;
    // jpeg_create_decompress has already allocated the marker reader, the
    // input controller and the master through the stock manager. Those
    // pointers stay live for the decode, so the stock manager has to stay
    // too. Destroying it here and allocating the next block with malloc
    // reused that storage and jpeg_read_header called a freed controller.
    jpeg_memory_mgr* previous;
    JpegLarge* large[2];
    JpegChunk* small[2];
    JpegVirt virt[32];
    int nvirt;
};

// Bytes before and after every block. The SIMD upsamplers index one row
// pointer below the array they are handed, and a short write off the end of
// a row must not land on the next pool object.
constexpr size_t kJpegPad = 4096;

void jpeg_fail(j_common_ptr cinfo) { cinfo->err->error_exit(cinfo); }

JpegOffheap* jpeg_mgr(j_common_ptr cinfo) {
    return reinterpret_cast<JpegOffheap*>(cinfo->mem);
}

void* jpeg_alloc_large(j_common_ptr cinfo, int pool, size_t n);

void* jpeg_alloc_small(j_common_ptr cinfo, int pool, size_t n) {
    // One block per request. A shared pool put the next object against this
    // one, and a short write off a row faulted jpeg_read_scanlines. Small
    // control blocks stay on the CRT heap (they are under the host_image
    // threshold); the sample and coefficient planes are not.
    return jpeg_alloc_large(cinfo, pool, n);
}

void* jpeg_alloc_large(j_common_ptr cinfo, int pool, size_t n) {
    JpegOffheap* m = jpeg_mgr(cinfo);
    if (pool < 0 || pool >= 2) jpeg_fail(cinfo);
    if (n == 0) n = 1;
    auto* node = static_cast<JpegLarge*>(host_image_alloc(sizeof(JpegLarge)));
    void* base = host_image_alloc(kJpegPad + n + kJpegPad);
    if (!node || !base) {
        host_image_free(node);
        host_image_free(base);
        jpeg_fail(cinfo);
    }
    std::memset(node, 0, sizeof(*node));
    std::memset(base, 0, kJpegPad + n + kJpegPad);
    node->base = base;
    node->next = m->large[pool];
    m->large[pool] = node;
    return static_cast<unsigned char*>(base) + kJpegPad;
}

JSAMPARRAY jpeg_alloc_sarray(j_common_ptr cinfo, int pool, JDIMENSION samplesperrow, JDIMENSION numrows) {
    if (samplesperrow == 0 || numrows == 0) jpeg_fail(cinfo);
    // libjpeg-turbo's SIMD upsamplers read a full aligned vector past the
    // last sample of a row. The stock manager rounds the stride up to
    // 2*ALIGN_SIZE (64 samples) so that read stays inside the allocation and
    // every row stays 32-byte aligned. Matching it is what keeps the decode
    // from faulting, and the extra samples are never part of the output.
    const JDIMENSION stride = (samplesperrow + 63u) & ~JDIMENSION(63);
    if (size_t(stride) > (SIZE_MAX / sizeof(JSAMPLE)) / numrows) jpeg_fail(cinfo);
    const size_t bytes = size_t(stride) * numrows * sizeof(JSAMPLE);
    auto* data = static_cast<JSAMPLE*>(jpeg_alloc_large(cinfo, pool, bytes));
    auto* rows = static_cast<JSAMPARRAY>(jpeg_alloc_small(cinfo, pool, sizeof(JSAMPROW) * numrows));
    for (JDIMENSION i = 0; i < numrows; ++i)
        rows[i] = data + size_t(i) * stride;
    return rows;
}

JBLOCKARRAY jpeg_alloc_barray(j_common_ptr cinfo, int pool, JDIMENSION blocksperrow, JDIMENSION numrows) {
    if (blocksperrow == 0 || numrows == 0 ||
        size_t(blocksperrow) > (SIZE_MAX / sizeof(JBLOCK)) / numrows)
        jpeg_fail(cinfo);
    const size_t bytes = size_t(blocksperrow) * numrows * sizeof(JBLOCK);
    auto* data = static_cast<JBLOCK*>(jpeg_alloc_large(cinfo, pool, bytes));
    auto* rows = static_cast<JBLOCKARRAY>(jpeg_alloc_small(cinfo, pool, sizeof(JBLOCKROW) * numrows));
    for (JDIMENSION i = 0; i < numrows; ++i)
        rows[i] = data + size_t(i) * blocksperrow;
    return rows;
}

jvirt_sarray_ptr jpeg_request_virt_sarray(j_common_ptr cinfo, int pool, boolean pre_zero,
                                          JDIMENSION samplesperrow, JDIMENSION numrows, JDIMENSION) {
    JpegOffheap* m = jpeg_mgr(cinfo);
    int id = -1;
    for (int i = 0; i < m->nvirt; ++i)
        if (!m->virt[i].live) { id = i; break; }
    if (id < 0) {
        if (m->nvirt >= int(sizeof(m->virt) / sizeof(m->virt[0]))) jpeg_fail(cinfo);
        id = m->nvirt++;
    }
    JpegVirt& v = m->virt[id];
    std::memset(&v, 0, sizeof(v));
    v.live = true;
    v.samples = true;
    v.pool = pool;
    v.pre_zero = pre_zero;
    v.per_row = samplesperrow;
    v.rows = numrows;
    // The control block is opaque to every libjpeg module except the memory
    // manager. The public header leaves the struct incomplete, so the id lives
    // in a block this manager allocated and the pointer itself is the token.
    auto* slot = static_cast<int*>(jpeg_alloc_small(cinfo, pool, sizeof(int)));
    *slot = id;
    return reinterpret_cast<jvirt_sarray_ptr>(slot);
}

jvirt_barray_ptr jpeg_request_virt_barray(j_common_ptr cinfo, int pool, boolean pre_zero,
                                          JDIMENSION blocksperrow, JDIMENSION numrows, JDIMENSION) {
    JpegOffheap* m = jpeg_mgr(cinfo);
    int id = -1;
    for (int i = 0; i < m->nvirt; ++i)
        if (!m->virt[i].live) { id = i; break; }
    if (id < 0) {
        if (m->nvirt >= int(sizeof(m->virt) / sizeof(m->virt[0]))) jpeg_fail(cinfo);
        id = m->nvirt++;
    }
    JpegVirt& v = m->virt[id];
    std::memset(&v, 0, sizeof(v));
    v.live = true;
    v.samples = false;
    v.pool = pool;
    v.pre_zero = pre_zero;
    v.per_row = blocksperrow;
    v.rows = numrows;
    auto* slot = static_cast<int*>(jpeg_alloc_small(cinfo, pool, sizeof(int)));
    *slot = id;
    return reinterpret_cast<jvirt_barray_ptr>(slot);
}

void jpeg_realize_virt(j_common_ptr cinfo) {
    JpegOffheap* m = jpeg_mgr(cinfo);
    for (int i = 0; i < m->nvirt; ++i) {
        JpegVirt& v = m->virt[i];
        if (!v.live || v.srows || v.brows) continue;
        if (v.samples) {
            v.srows = jpeg_alloc_sarray(cinfo, v.pool, v.per_row, v.rows);
            if (v.pre_zero)
                for (JDIMENSION r = 0; r < v.rows; ++r)
                    std::memset(v.srows[r], 0, ((size_t(v.per_row) + 63u) & ~size_t(63)) * sizeof(JSAMPLE));
        } else {
            v.brows = jpeg_alloc_barray(cinfo, v.pool, v.per_row, v.rows);
            if (v.pre_zero)
                for (JDIMENSION r = 0; r < v.rows; ++r)
                    std::memset(v.brows[r], 0, size_t(v.per_row) * sizeof(JBLOCK));
        }
    }
}

JSAMPARRAY jpeg_access_virt_sarray(j_common_ptr cinfo, jvirt_sarray_ptr ptr, JDIMENSION start_row,
                                   JDIMENSION num_rows, boolean) {
    JpegOffheap* m = jpeg_mgr(cinfo);
    const int id = ptr ? *reinterpret_cast<int*>(ptr) : -1;
    if (id < 0 || id >= m->nvirt || !m->virt[id].live || !m->virt[id].srows) jpeg_fail(cinfo);
    const JpegVirt& v = m->virt[id];
    if (num_rows > v.rows || start_row > v.rows - num_rows) jpeg_fail(cinfo);
    return v.srows + start_row;
}

JBLOCKARRAY jpeg_access_virt_barray(j_common_ptr cinfo, jvirt_barray_ptr ptr, JDIMENSION start_row,
                                    JDIMENSION num_rows, boolean) {
    JpegOffheap* m = jpeg_mgr(cinfo);
    const int id = ptr ? *reinterpret_cast<int*>(ptr) : -1;
    if (id < 0 || id >= m->nvirt || !m->virt[id].live || !m->virt[id].brows) jpeg_fail(cinfo);
    const JpegVirt& v = m->virt[id];
    if (num_rows > v.rows || start_row > v.rows - num_rows) jpeg_fail(cinfo);
    return v.brows + start_row;
}

void jpeg_free_pool(j_common_ptr cinfo, int pool) {
    JpegOffheap* m = jpeg_mgr(cinfo);
    if (pool < 0 || pool >= 2) jpeg_fail(cinfo);
    for (int i = 0; i < m->nvirt; ++i) {
        if (m->virt[i].live && m->virt[i].pool == pool) {
            m->virt[i].live = false;
            m->virt[i].srows = nullptr;
            m->virt[i].brows = nullptr;
        }
    }
    JpegLarge* node = m->large[pool];
    while (node) {
        JpegLarge* next = node->next;
        host_image_free(node->base);
        host_image_free(node);
        node = next;
    }
    m->large[pool] = nullptr;
    JpegChunk* chunk = m->small[pool];
    while (chunk) {
        JpegChunk* next = chunk->next;
        host_image_free(chunk->base);
        chunk = next;
    }
    m->small[pool] = nullptr;
}

void jpeg_self_destruct(j_common_ptr cinfo) {
    JpegOffheap* m = jpeg_mgr(cinfo);
    if (!m) return;
    jpeg_free_pool(cinfo, JPOOL_IMAGE);
    jpeg_free_pool(cinfo, JPOOL_PERMANENT);
    jpeg_memory_mgr* previous = m->previous;
    cinfo->mem = previous;
    host_image_free(m);
    if (previous && previous->self_destruct) previous->self_destruct(cinfo);
}

}  // namespace

// Replaces the manager jpeg_create_decompress just installed. Returns false
// only when the replacement itself cannot be allocated; the stock manager is
// still in place in that case.
inline bool install_jpeg_offheap(jpeg_decompress_struct* info) {
    void* mem = host_image_alloc(sizeof(JpegOffheap));
    if (!mem) return false;
    auto* m = static_cast<JpegOffheap*>(mem);
    std::memset(m, 0, sizeof(*m));
    m->pub.alloc_small = jpeg_alloc_small;
    m->pub.alloc_large = jpeg_alloc_large;
    m->pub.alloc_sarray = jpeg_alloc_sarray;
    m->pub.alloc_barray = jpeg_alloc_barray;
    m->pub.request_virt_sarray = jpeg_request_virt_sarray;
    m->pub.request_virt_barray = jpeg_request_virt_barray;
    m->pub.realize_virt_arrays = jpeg_realize_virt;
    m->pub.access_virt_sarray = jpeg_access_virt_sarray;
    m->pub.access_virt_barray = jpeg_access_virt_barray;
    m->pub.free_pool = jpeg_free_pool;
    m->pub.self_destruct = jpeg_self_destruct;
    m->pub.max_memory_to_use = 1024L * 1024L * 1024L;
    m->pub.max_alloc_chunk = 1024L * 1024L * 1024L;
    m->previous = info->mem;
    info->mem = &m->pub;
    return true;
}

}  // namespace spkhost
