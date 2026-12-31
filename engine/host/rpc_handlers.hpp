#pragma once

#include "rpc_transport.hpp"

namespace spkhost::app {

using spk::Json;
struct HostContext;

Json m_hello(const Request&);
Json m_params_schema(const Request&);
Json m_print_lut_catalog(const Request&);
Json m_warm_up(const Request& q);
Json m_probe(const Request& q);
Json m_thumbnail(const Request& q, std::vector<uint8_t>& payload);
Json m_memory_report(HostContext& host, const Request&);
Json m_trim_idle_memory(HostContext& host, const Request&);
Json m_open(HostContext& host, const Request& q, bool parent_running = false);
Json m_pair(HostContext& host, const Request& q, bool updating, bool parent_running = false);
Json m_redecode(HostContext& host, const Request& q);
Json m_close(HostContext& host, const Request& q);
Json m_set_params(HostContext& host, const Request& q);
Json m_get_params(HostContext& host, const Request& q);
Json m_retouch_apply(HostContext& host, const Request& q);
Json m_retouch_sync(HostContext& host, const Request& q);
Json m_render_linear_print(const Request& q, std::vector<uint8_t>& payload,
                           ShmSlotGuard& prewritten_shm);
Json m_sample_linear_print(const Request& q);
Json m_prepare_linear_view(const Request& q, std::vector<uint8_t>& payload);
Json m_mask_preview(HostContext& host, const Request& q, std::vector<uint8_t>& payload);
Json m_render_view(const Request& q, std::vector<uint8_t>& payload,
                   ShmSlotGuard* prewritten_shm);
Json m_render_source(const Request& q, std::vector<uint8_t>& payload);
Json m_pick_neutral(const Request& q);
Json m_solve(const Request& q);
Json m_render(const Request& q, std::vector<uint8_t>& payload);
Json m_scene_latitude(const Request& q);
Json m_overscan_geometry(const Request& q);
Json m_preview_stock_lut(const Request& q, std::vector<uint8_t>& payload);
Json m_progress(const Request& q);
Json m_export_frame(HostContext& host, const Request& q, std::vector<uint8_t>* proof_payload = nullptr, bool cineon = false);
Json m_export_image(HostContext& host, const Request& q);
Json m_write_image(HostContext& host, const Request& q);
Json m_export_cube(HostContext& host, const Request& q);
Json m_export_di(HostContext& host, const Request& q);

Json m_set_segmentation_model(HostContext& host, const Request& q);
Json m_configure_ai_models(HostContext& host, const Request& q);
Json m_configure_ai_runtime(const Request& q);
Json m_ai_runtime_status(const Request&);
Json m_ai_unload(const Request& q);

} // namespace spkhost::app
