"""Only derive reviewable bytes in memory. U is the scoped intervention, T adds evidence."""

import hashlib
from pathlib import Path

ORIGINAL = {
    "host/main.cpp": "028d1fde1342bd40ea8fb441414d69e7c7b2b92aa1bf7cf70111ef6beb0fb776",
    "host/export_handlers.cpp": "de9eb71ee6de832d8b497e0a7be62046301729f3b5e27044128781320532f2a3",
    "src/pipeline/engine.cpp": "3ff5cf7f5d1f70e7e01e86d381d0e32185a757a2a377e312b66f05f3f3469090",
    "src/pipeline/pipeline.cpp": "cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00",
    "src/gpu/vulkan_gpu.cpp": "9da57377f61d987f6effee4c39ee1e5fccd746485aa1b99d005640ea790ffecd",
}
HOST, EXPORT, ENGINE, PIPE, GPU = ORIGINAL


def once(raw, source, target):
    if not source or raw.count(source) != 1 or not target:
        raise ValueError("unique insertion anchor: " + source[:80])
    return raw.replace(source, target)


def apply(raw, edits):
    value = raw
    for old, new in edits:
        value = once(value, old, new)
    reverse = value
    for old, new in edits[::-1]:
        reverse = once(reverse, new, old)
    if reverse != raw:
        raise ValueError("source rollback")
    return value


def before(anchor, code):
    return anchor, code + "\n" + anchor


def after(anchor, code):
    return anchor, anchor + "\n" + code


def host(which, observe):
    preview = which == HOST
    if preview:
        sync = "    sync_optical_print_exposure(g, *s, req, subject_layout, &optical);"
        log = "    log_node_timings(s->handle);"
        finish = "    p1::current.finish(optical, v.print_cached);"
    else:
        sync = "    sync_optical_print_exposure(host, *s, req, subject_layout, &rendered.optical);"
        log = "    req.proof_local_fallback = {};\n    log_node_timings(s->handle);"
        finish = "    p1::current.finish(rendered.optical, rendered.v.print_cached);"
    call = "    p1::current.begin(s->handle, req, " + str(preview).lower() + ", 'U');"
    if observe:
        return [(call, call.replace("'U'", "'T'"))]
    return [before(sync, call), before(log, finish)]


HASH = "    const uint64_t hash = print_exposure_map_hash(ev, count);"
UP = "    state.print_exposure_map = std::move(uploaded);"
RUN = "        if (request.cineon) {\n            if (session->params.film.info.is_positive())"
MARK = "    const Image negative = cur;\n"
SCOPE = """    auto& pj = p1::current;
    p1::need(gw == 320 && gh == 240);
    pj.carrier(session, tier_name, ev, count);
    std::vector<float> zero_map;
    if (pj.role == 'B') {
        zero_map.assign(count, 0.0f);
        ev = zero_map.data();
    }"""

BIND = """        auto& study = p1::current;
        p1::need(study.sink && study.session == session && study.request == &request &&
                 !study.engine && !study.printed && study.tier() == request.tier &&
                 working_linear && !result.print_cached && !request.sample_linear_print &&
                 !request.capture_linear_print && !session->params.settings.striped &&
                 !no_film && !request.cineon && !check_mapping && mapped == study.mapped() &&
                 state.print_exposure_map.get() == study.sent &&
                 negative.w == 320 && negative.h == 240 && negative.c == 3 &&
                 source.w == 320 && source.h == 240 && session->pipeline);
        if (mapped) {
            p1::need(state.map_gw == 320 && state.map_gh == 240 &&
                     state.map_hash == study.content);
            if (study.group == 'T') study.record("state_hash", &state.map_hash, sizeof state.map_hash);
        } else p1::need(!state.map_hash && !state.map_gw && !state.map_gh);
        study.engine = session->pipeline.get();
        study.attached = state.print_exposure_map.get();"""

BEGIN = """    auto& trial = p1::current;
    const bool selected = trial.sink && trial.engine == this;
    if (selected) {
        p1::need(!trial.printed && in.print_output == PrintOutput::WorkingLinear &&
                 minilab_active_ && !di_active_ && !mask_on_ &&
                 !negative_hue_active_ && !params_.io.scan_film && !overscan_wanted() &&
                 pointwise_fusion_enabled() && enlarger_blur_sigma() == 0.0 &&
                 !print_grain_wanted() && !saunderson_wanted() && !bw_active_ &&
                 progress_ && progress_->detailed && !band_row0_ &&
                 cur.w == 320 && cur.h == 240 && cur.c == 3 &&
                 dodge_burn_active_ == trial.mapped());
        if (dodge_burn_active_) {
            p1::need(dodge_burn_map_ && !dodge_burn_identity_ &&
                     dodge_burn_map_.get() == trial.attached &&
                     dodge_burn_gw_ == 320 && dodge_burn_gh_ == 240);
        }
        trial.printed = true;
    }
    const bool study_split = selected && trial.role == 'S';
    const bool study_optical = study_split || (selected && trial.role == 'F');"""

RECIPE = """        p1::need(p1::frame != nullptr);
        p1::frame->table = minilab_table_.get();
        const auto& fi = params_.film.info;
        const auto& f4 = params_.film_render.fuji_fourth_layer;
        const auto& stock = fi.base_stock.empty() ? fi.stock : fi.base_stock;
        p1::need(p1::frame && p1::frame->last == cur.buf.get() && p1::frame->owner == gpu_ &&
                 fi.stock == "kodak_vision3_50d" && params_.print.info.stock == "kodak_2383" &&
                 f4 == "auto" && !fi.is_bw() &&
                 fuji_fourth_layer_for_stock(stock, f4, fi.is_bw()).strength == 0.0 &&
                 !std::getenv("SPK_V2_REFERENCE_OPTICAL") && !std::getenv("SPK_NEGATIVE_HUE") &&
                 !std::getenv("SPEKTRAFILM_DISABLE_FUSION") &&
                 !params_.film_render.grain.active && !params_.film_render.halation.active &&
                 !params_.print_render.glare.active &&
                 params_.enlarger.print_exposure == 1.0 &&
                 params_.enlarger.y_filter_shift == 0.0 && params_.enlarger.m_filter_shift == 0.0 &&
                 params_.enlarger.preflash_exposure <= 0.0);
        const float coefficients[9] = {
            float(print_gain_[0]), float(print_gain_[1]), float(print_gain_[2]),
            float(print_offset_[0]), float(print_offset_[1]), float(print_offset_[2]),
            float(print_exposure_gain_[0]), float(print_exposure_gain_[1]),
            float(print_exposure_gain_[2])};
        gpu::Buffer* bound[16] = {baked_.print_curve_x.get(), baked_.print_curve_inv.get(),
            baked_.print_curve_y.get(), baked_.scan_chd.get(), baked_.scan_base.get(),
            baked_.scan_ixs.get(), baked_.xyz_to_rgb.get(), print_chd_.get(), print_base_.get(),
            print_ixs_.get(), baked_.di_chd.get(), baked_.di_zero_base.get(), baked_.di_ixs.get(),
            baked_.di_curve_x.get(), baked_.di_curve_inv.get(), baked_.di_curve_y.get()};
        std::copy(bound, bound + 16, p1::frame->material);
        p1::emit("curve_x", baked_.print_curve_x);
        p1::emit("curve_inv", baked_.print_curve_inv);
        p1::emit("curve_y", baked_.print_curve_y);
        p1::emit("scan_chd", baked_.scan_chd);
        p1::emit("scan_base", baked_.scan_base);
        p1::emit("scan_ixs", baked_.scan_ixs);
        p1::emit("matrix", baked_.xyz_to_rgb);
        p1::emit("chd", print_chd_);
        p1::emit("base", print_base_);
        p1::emit("ixs", print_ixs_);
        p1::need(baked_.print_curve_k == 256 && minilab_side_ == 65 && di_.curve.k == 561);
        for (int i = 0; i < 3; ++i) {
            p1::need(coefficients[i] == float(print_constants_.gain[i]) &&
                     coefficients[3+i] == float(print_constants_.offset[i]) &&
                     coefficients[6+i] == 1.0f);
        }
        trial.record("recipe", coefficients, sizeof coefficients);"""


def engine(observe):
    if not observe:
        return [
            before(HASH, SCOPE),
            after(HASH, "    pj.content = hash;"),
            before(UP, "    pj.sent = uploaded.get();"),
            before(RUN, BIND),
        ]
    end = ("            if (!gpu->flush(error)) return false;\n"
           "            if (!gpu->try_promote_persistent(rgb.buf.get(), rgb.bytes())) {")
    return [
        before(UP, '    pj.record("effective_map", ev, count * sizeof(float));'),
        before(RUN, "        p1::Witness witness(gpu, negative.buf.get());"),
        (end, end.replace("            if (!gpu->try_promote", """            if (!witness.collect(rgb.buf.get(), error)) return false;
            if (!gpu->try_promote""")),
    ]


def pipeline(observe):
    if observe:
        return [
            after("        baked_.print_curve_x = gpu_->upload_persistent_f32(t.x.data(), t.x.size(), error);",
                  "        if (baked_.print_curve_x) p1::pin(\"curve_x\", baked_.print_curve_x, t.x.data(), t.x.size());"),
            after("        baked_.print_curve_inv = gpu_->upload_persistent_f32(t.inv.data(), t.inv.size(), error);",
                  "        if (baked_.print_curve_inv) p1::pin(\"curve_inv\", baked_.print_curve_inv, t.inv.data(), t.inv.size());"),
            after("        baked_.print_curve_y = gpu_->upload_persistent_f32(t.y.data(), t.y.size(), error);",
                  "        if (baked_.print_curve_y) p1::pin(\"curve_y\", baked_.print_curve_y, t.y.data(), t.y.size());"),
            after("        baked_.scan_chd = gpu_->upload_persistent_f32(sc.channel_density.data(), sc.channel_density.size(), error);",
                  "        if (baked_.scan_chd) p1::pin(\"scan_chd\", baked_.scan_chd, sc.channel_density.data(), sc.channel_density.size());"),
            after("        baked_.scan_base = gpu_->upload_persistent_f32(sc.base_density.data(), sc.base_density.size(), error);",
                  "        if (baked_.scan_base) p1::pin(\"scan_base\", baked_.scan_base, sc.base_density.data(), sc.base_density.size());"),
            after("        baked_.scan_ixs = gpu_->upload_persistent_f32(sc.illum_x_sens.data(), sc.illum_x_sens.size(), error);",
                  "        if (baked_.scan_ixs) p1::pin(\"scan_ixs\", baked_.scan_ixs, sc.illum_x_sens.data(), sc.illum_x_sens.size());"),
            after("        baked_.xyz_to_rgb = gpu_->upload_persistent_f32(row, 9, error);",
                  "        if (baked_.xyz_to_rgb) p1::pin(\"matrix\", baked_.xyz_to_rgb, row, 9);"),
            after("    print_chd_ = gpu_->upload_persistent_f32(sc.channel_density.data(), sc.channel_density.size(), error);",
                  "    if (print_chd_) p1::pin(\"chd\", print_chd_, sc.channel_density.data(), sc.channel_density.size());"),
            after("    print_base_ = gpu_->upload_persistent_f32(sc.base_density.data(), sc.base_density.size(), error);",
                  "    if (print_base_) p1::pin(\"base\", print_base_, sc.base_density.data(), sc.base_density.size());"),
            after("    print_ixs_ = gpu_->upload_persistent_f32(sc.illum_x_sens.data(), sc.illum_x_sens.size(), error);",
                  "    if (print_ixs_) p1::pin(\"ixs\", print_ixs_, sc.illum_x_sens.data(), sc.illum_x_sens.size());"),
            before("        trial.printed = true;", RECIPE),
        ]
    lookup = "if (minilab_active_ && !dodge_burn_active_) {"
    fusion = "if (pointwise_fusion_enabled() && !blur_enlarger && !dodge_burn_active_) {"
    return [
        after(MARK, BEGIN),
        (lookup, lookup[:-3] + " && !study_optical) {"),
        (fusion, fusion[:-3] + " && !study_split) {"),
    ]

DISPATCH = r"""
        if (p1::current.sink && p1::current.sent) {
            for (size_t i = 0; i < args.size(); ++i) {
                if (args[i].buffer == p1::current.sent)
                    p1::need(p1::frame && i == 1 && !std::strcmp(spec->name, "spk_optical_dodge_burn") &&
                             pipeline->buffer_access[i] == VK_ACCESS_SHADER_READ_BIT);
            }
        }
        if (auto* obs = p1::frame) {
            using p1::need;
            need(obs->owner == this && modern_ && !sync_dispatch_ && spec->workgroup == 256 &&
                 pipelines_.count(variant) && &pipelines_.at(variant) == pipeline &&
                 pipeline->pipeline && set && pipeline->layout && args.size() >= 4 &&
                 args.front().buffer && args.back().buffer && args.back().buffer->requested_bytes == obs->rgb &&
                 n_writes == descriptor_count);
            const std::string tag = obs->begin(kernel, spec->name, variant, n_threads, groups_x,
                groups_y, args.size(), args.front().buffer, args.back().buffer);
            const bool table = !std::strncmp(spec->name, "spk_minilab", 11);
            const bool sample = !std::strcmp(spec->name, "spk_optical_dodge_burn");
            const bool scan = !std::strcmp(spec->name, "spk_spectral_epilogue") &&
                              (p1::current.role == 'A' || obs->calls > 1);
            if (table) need(p1::current.role == 'A' && args.size() == 13 &&
                            args[9].buffer && args[9].buffer == obs->table);
            if (sample) need(args.size() == 4 && p1::current.sent && args[1].buffer == p1::current.sent &&
                             args[1].buffer->persistent && args[1].buffer->requested_bytes == 307200);
            const auto group = [&](size_t base, size_t slot, size_t count) {
                need(slot + count < args.size() && base + count <= 16);
                for (size_t j = 0; j < count; ++j)
                    need(args[slot+j].buffer && obs->material[base+j] == args[slot+j].buffer);
            };
            if (table) {
                group(10, 1, 3);
                group(13, 6, 3);
            }
            if (!std::strcmp(spec->name, "spk_spectral_epilogue")) group(scan ? 3 : 7, 1, 3);
            if (!std::strcmp(spec->name, "spk_matmul3")) group(6, 1, 1);
            if (!std::strcmp(spec->name, "spk_curves")) group(0, 1, 3);
            if (!std::strcmp(spec->name, "spk_print_expose_develop")) {
                group(7, 1, 3);
                group(0, 5, 3);
            }
            std::string kinds;
            for (uint32_t i = 0; i < args.size(); ++i) {
                const auto& arg = args[i];
                const auto key = tag + "_" + std::to_string(i);
                const VkWriteDescriptorSet* descriptor = nullptr;
                for (uint32_t j = 0; j < n_writes; ++j) {
                    if (writes[j].dstBinding != i) continue;
                    need(!descriptor && writes[j].dstSet == set && writes[j].descriptorCount == 1);
                    descriptor = &writes[j];
                }
                if (const auto* slot = push_slots[i]) {
                    need(!descriptor && !arg.buffer && arg.bytes && push &&
                         slot->bytes == arg.size && slot->offset + arg.size <= push->bytes);
                    const auto* raw = push_data.data() + slot->offset;
                    need(!std::memcmp(arg.bytes, raw, arg.size));
                    p1::current.record(key, raw, arg.size);
                    kinds += 'p';
                    continue;
                }
                need(descriptor != nullptr);
                if (int(i) == spec->image_binding) {
                    auto* b = arg.buffer;
                    need(table && i == 9 && b && b->image &&
                         descriptor->descriptorType == VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER &&
                         descriptor->pImageInfo == &sampled_lut && sampled_lut.sampler == b->sampler &&
                         sampled_lut.imageView == b->image_view &&
                         sampled_lut.imageLayout == VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL &&
                         b->linear_lut == !std::strcmp(spec->name, "spk_minilab_image_linear"));
                    kinds += 'l';
                    continue;
                }
                const auto& info = infos[i];
                need(descriptor->descriptorType == VK_DESCRIPTOR_TYPE_STORAGE_BUFFER &&
                     descriptor->pBufferInfo == &info && info.buffer);
                if (auto* b = arg.buffer) {
                    const bool dst = i + 1 == args.size();
                    need(info.buffer == b->handle && !info.offset && info.range == b->bytes &&
                         b->requested_bytes <= info.range && b->requested_bytes > 0 &&
                         (dst ? (pipeline->buffer_access[i] & VK_ACCESS_SHADER_WRITE_BIT) != 0
                              : pipeline->buffer_access[i] == VK_ACCESS_SHADER_READ_BIT));
                    kinds += dst ? 'w' : 'r';
                    if (i && !(table && !dst) && !(scan && dst))
                        obs->hold(key, b, b->requested_bytes);
                    if (i == 0) need(b->requested_bytes == obs->rgb);
                } else {
                    need(arg.bytes && info.buffer == inline_arena_.handle && info.range == arg.size &&
                         info.offset + info.range <= inline_arena_.bytes);
                    const auto* raw = static_cast<const unsigned char*>(inline_arena_.mapped) + info.offset;
                    need(!std::memcmp(raw, arg.bytes, arg.size));
                    p1::current.record(key, raw, arg.size);
                    kinds += 'i';
                }
            }
            p1::current.text(tag + "_bindings", kinds);
        }"""


def gpu():
    dispatch = "        vkCmdDispatch(batch_cb_, uint32_t(groups_x), uint32_t(groups_y), 1);"
    submit = "        adapt_batch_budget(submit_ms, dispatches);"
    head = """    bool flush(std::string& error) override {
        std::lock_guard<std::mutex> lock(dispatch_mutex_);
        return finish_batch(error);
    }"""
    flush = head.replace("return finish_batch(error);", """const bool ok = finish_batch(error);
        if (p1::current.sink) p1::need(ok);
        if (p1::frame) p1::frame->flush();
        return ok;""")
    return [
        after(dispatch, DISPATCH),
        after(submit, "        if (p1::frame) p1::frame->submit(dispatches);"),
        (head, flush),
    ]


def edits(file, observe):
    result = []
    if not observe and file == GPU:
        return []
    anchor = "#include <algorithm>"
    if not observe:
        blocks = '#include "print_scope.hpp"'
        if file == ENGINE:
            blocks += "\nthread_local p1::Job p1::current;"
        result.append(before(anchor, blocks))
    elif file not in (HOST, EXPORT):
        blocks = '#include "print_observe.hpp"'
        if file == ENGINE:
            blocks += "\nthread_local p1::Witness* p1::frame = nullptr;"
        if file == PIPE:
            blocks += '\n#include "fuji_fourth_layer.hpp"\n' + r"""// Preserve the CPU arguments of actual persistent uploads, without owning the GPU objects.
#include <map>
#include <mutex>
namespace p1 {
struct Sent {
    std::string key;
    std::vector<float> values;
};
static std::map<Buffer*, Sent> uploads;
static std::mutex uploads_lock;

static void pin(const char* key, const BufferRef& dst, const double* src, std::size_t n) {
    std::lock_guard guard(uploads_lock);
    need(dst && src && n && n <= 65536);
    uploads[dst.get()] = {key, std::vector<float>(src, src + n)};
    need(uploads.size() <= 256);
}
static void emit(const char* key, const BufferRef& dst) {
    std::lock_guard guard(uploads_lock);
    const auto it = uploads.find(dst.get());
    need(it != uploads.end() && it->second.key == key);
    const auto& data = it->second.values;
    current.record(std::string("host_") + key, data.data(), data.size() * sizeof(float));
}
} // namespace p1
"""
        if file == GPU:
            blocks += '\n#ifdef CLEARROLL_DEV_SHADER_RELOAD\n#error "no shader reload"\n#endif'
        result.append(before(anchor, blocks))
    if file in (HOST, EXPORT):
        result.extend(host(file, observe))
    elif file == ENGINE:
        result.extend(engine(observe))
    elif file == PIPE:
        result.extend(pipeline(observe))
    else:
        result.extend(gpu())
    return result


def generated(engine, version):
    if version not in ("U", "T"):
        raise ValueError("unregistered version")
    engine = Path(engine)
    result = {}
    for file, lock in ORIGINAL.items():
        data = (engine / file).read_bytes()
        if hashlib.sha256(data).hexdigest() != lock:
            raise ValueError("upstream drift " + file)
        unobserved = apply(data.decode("utf-8"), edits(file, False))
        if version == "T":
            generated_unit = apply(unobserved, edits(file, True))
        elif file != GPU:
            generated_unit = unobserved
        else:
            continue
        result[Path(file).name] = generated_unit.encode("utf-8")
    for name in ["print_scope.hpp"] + (["print_observe.hpp"] if version == "T" else []):
        result[name] = Path(__file__).with_name(name).read_bytes()
    return result
