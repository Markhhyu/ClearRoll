#include "rpc_router.hpp"
#include "host_context.hpp"

#include <unordered_map>

#include "pair_source.hpp"
#include "platform.hpp"
#include "rpc_common.hpp"
#include "rpc_handlers.hpp"

namespace spkhost::app {
namespace {

template<Json (*Handler)(const Request&)>
Json handle(HostContext&, const Request& q, RpcOutput&) {
    return Handler(q);
}

template<Json (*Handler)(const Request&, std::vector<uint8_t>&)>
Json handle_payload(HostContext&, const Request& q, RpcOutput& output) {
    return Handler(q, output.payload);
}

template<Json (*Handler)(HostContext&, const Request&)>
Json handle_context(HostContext& host, const Request& q, RpcOutput&) {
    return Handler(host, q);
}

const std::unordered_map<std::string_view, RpcMethod> methods{
    {"hello", {handle<m_hello>, RpcLane::Metadata}},
    {"params_schema", {handle<m_params_schema>, RpcLane::Metadata}},
    {"print_lut_catalog", {handle<m_print_lut_catalog>, RpcLane::Metadata}},
    {"memory_report", {handle_context<m_memory_report>, RpcLane::Metadata}},
    {"trim_idle_memory", {handle_context<m_trim_idle_memory>, RpcLane::Metadata}},
    {"warm_up", {handle<m_warm_up>}},
    {"probe", {handle<m_probe>, RpcLane::Probe}},
    {"thumbnail", {[](HostContext& host, const Request& q, RpcOutput& out) {
        const auto id = optional_string(q.params, "progress_id");
        host.check_progress_cancelled(id);
        auto reply = m_thumbnail(q, out.payload);
        host.check_progress_cancelled(id);
        return reply;
    }, RpcLane::Thumbnail}},
    {"open", {[](HostContext& host, const Request& q, RpcOutput&) {
        return pair_path(utf8_path(q.params.at("path").as_string())) ? m_pair(host, q, false, false) : m_open(host, q);
    }}},
    {"open_pair", {[](HostContext& host, const Request& q, RpcOutput&) {
        return m_pair(host, q, false, false);
    }}},
    {"update_pair", {[](HostContext& host, const Request& q, RpcOutput&) {
        return m_pair(host, q, true, false);
    }}},
    {"close", {handle_context<m_close>}},
    {"redecode", {handle_context<m_redecode>}},
    {"set_params", {handle_context<m_set_params>}},
    {"get_params", {handle_context<m_get_params>, RpcLane::Metadata}},
    {"solve", {handle<m_solve>}},
    {"render", {handle_payload<m_render>}},
    {"render_linear_print", {[](HostContext&, const Request& q, RpcOutput& output) {
        return m_render_linear_print(q, output.payload, output.prewritten);
    }}},
    {"sample_linear_print", {handle<m_sample_linear_print>}},
    {"prepare_linear_view", {handle_payload<m_prepare_linear_view>}},
    {"mask_preview", {[](HostContext& host, const Request& q, RpcOutput& output) {
        return m_mask_preview(host, q, output.payload);
    }}},
    {"render_view", {[](HostContext&, const Request& q, RpcOutput& output) {
        return m_render_view(q, output.payload, &output.prewritten);
    }}},
    {"render_source", {handle_payload<m_render_source>}},
    {"pick_neutral", {handle<m_pick_neutral>}},
    {"export_frame", {[](HostContext& host, const Request& q, RpcOutput&) {
        return m_export_frame(host, q, nullptr, false);
    }, RpcLane::ExportFrame}},
    {"export_cineon", {[](HostContext& host, const Request& q, RpcOutput&) {
        return m_export_frame(host, q, nullptr, true);
    }, RpcLane::ExportCineon}},
    {"render_proof", {[](HostContext& host, const Request& q, RpcOutput& output) {
        return m_export_frame(host, q, &output.payload, false);
    }}},
    {"scene_latitude", {handle<m_scene_latitude>}},
    {"overscan_geometry", {handle<m_overscan_geometry>, RpcLane::Metadata}},
    {"preview_stock_lut", {handle_payload<m_preview_stock_lut>}},
    {"progress", {handle<m_progress>, RpcLane::Metadata}},
    {"export_image", {handle_context<m_export_image>}},
    {"write_image", {handle_context<m_write_image>}},
    {"export_cube", {handle_context<m_export_cube>}},
    {"export_di", {handle_context<m_export_di>}},
    {"retouch_apply", {handle_context<m_retouch_apply>}},
    {"retouch_sync", {handle_context<m_retouch_sync>}},
    {"set_segmentation_model", {handle_context<m_set_segmentation_model>}},
    {"configure_ai_models", {handle_context<m_configure_ai_models>}},
    {"configure_ai_runtime", {handle<m_configure_ai_runtime>}},
    {"ai_runtime_status", {handle<m_ai_runtime_status>}},
    {"ai_unload", {handle<m_ai_unload>}},
    {"ping", {nullptr, RpcLane::Ping}},
    {"cancel", {nullptr, RpcLane::Cancel}},
    {"prefetch", {nullptr, RpcLane::Prefetch}},
    {"shutdown", {nullptr, RpcLane::Shutdown}},
    // Preserve the legacy unknown-method reply without refreshing renderer activity.
    {"capabilities", {nullptr, RpcLane::Metadata}},
};

} // namespace

const RpcMethod& find_rpc_method(std::string_view name) {
    const auto it = methods.find(name);
    static constexpr RpcMethod unknown{};
    return it == methods.end() ? unknown : it->second;
}

Json RpcMethod::invoke(HostContext& host, const Request& request, RpcOutput& output) const {
    if (!handler) throw HostError{"unsupported", "unknown method '" + request.method + "'"};
    return handler(host, request, output);
}

RpcLane select_rpc_lane(const RpcMethod& method, const Request& request,
                        bool has_cpu_pool, bool has_export_pipeline) {
    const auto& params = request.params;
    switch (method.lane) {
    case RpcLane::ExportFrame:
    case RpcLane::ExportCineon: {
        if (!has_export_pipeline || !optional_string(params, "session").empty() || params.has("pair"))
            return RpcLane::Interactive;
        const auto src = optional_string(params, "source_path");
        return !src.empty() && !pair_path(utf8_path(src)) ? method.lane : RpcLane::Interactive;
    }
    case RpcLane::Probe:
        return has_cpu_pool ? method.lane : RpcLane::Interactive;
    case RpcLane::Thumbnail: {
        if (!has_cpu_pool) return RpcLane::Interactive;
        const auto path = optional_string(params, "path");
        return !path.empty() && !pair_path(utf8_path(path)) ? method.lane : RpcLane::Interactive;
    }
    default:
        return method.lane;
    }
}

} // namespace spkhost::app
