"""CR396-STAGE2 #404 WHITE-CACHE reachability: static audit of mainline 824f5f5e.

Reads fixed git objects only.  It never builds, opens a desktop window, touches
the GPU, installs into a user profile or reads private material.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

FORMAT = "cr396-stage2-white-route-audit-v1"
MAINLINE = "824f5f5e1537ef818a9e60650aadca6e0f5cb97d"
RESEARCH = "9fb5914738629f3b8fcb694dab0809423faeda4b"
ROOT = Path(__file__).resolve().parents[4]

# SHA-256 of the fixed mainline blobs this item compiles or anchors on.
# A mismatch stops the audit instead of silently auditing another revision.
SOURCE_SHA256 = {
    "desktop/src-tauri/src/packs/pack_validate.rs":
        "033d7b1d80ce60a84946d3740ebe0bb3c223db89dfb0afd24751892d6d9fef58",
    "desktop/src-tauri/src/packs/pack_install.rs":
        "aec2e72c705db14556e6405800cca96b18ed26222b9bb1ef259ee7ccd9f0944f",
    "desktop/src-tauri/src/packs/pack_registry.rs":
        "06fe0cf0506cd1de44a498e18e9d6896a4f82d18b1074cef46ef97817e2d1511",
    "desktop/src-tauri/src/pack_install_job.rs":
        "74253a92792147f2cc6857defa874b3967890111939b5884bf385a8fba9dde67",
    "desktop/src-tauri/src/packs.rs":
        "9d60f22d9dcb2a4e954cc0f155fde006be572b27d4f8d2c5772f89ce309c38a5",
    "desktop/src/state/sessionRuntime.ts":
        "102c98f0394a8cc5f162eddaae328d02e5dc5afe0f41d60588f1f44232038595",
    "desktop/src/state/session.ts":
        "f429afb1a144f33272009042795ec07beb01da69882cf392f6fea212931e90a5",
    "desktop/src/state/filmActions.ts":
        "d6a844a37439cf1b4e25f0ddaa22062c314210e6a05f56f28f02fe85cdb976dc",
    "desktop/src/shared/packRefs.ts":
        "22a5cbd2244c907b316cd18ac132c9c373074105d4210e28b338686f1ad98b8e",
    "desktop/src/state/session-film-stage.test.ts":
        "532409bef2aea0ba61a76d6ee01910d169f5921b6fc6d1333da869bbe2fe216f",
    "desktop/src-tauri/src/host.rs":
        "524f4f7c7016ae2a1008808499d4ef95b9bee4432bd6de29cd3a30090b3a8dba",
    "engine/host/host_context.cpp":
        "0ba87829f1838374c79b389830493ea56d6782497daef18ae2ce708eef4ff5bd",
    "engine/host/main.cpp":
        "adac2998a6e7839370a56bd8da259bd0f87bb102be14d17306367e58923d2b8b",
    "engine/src/pipeline/engine.cpp":
        "5c5256663224cd04d49380bc9c3f5773a470fa2038b9f502b7ad59a7fb147719",
    "engine/src/pipeline/pipeline.cpp":
        "cbd96c5d488c086e2ccbebf89cd6d4d2b5c260c217436dd61d5298fe9a200f00",
    "engine/src/core/setup_cache.cpp":
        "c2fbd0b1af71b0f931fad2222354e5e902202a025bd5b5071564430fc071b5db",
    "engine/src/core/setup_cache.hpp":
        "c429d85280efc59341873783e00160a238b1943e7e5a4f74d05d14f0a2e966a4",
    "engine/src/core/hanatos.cpp":
        "c819e3b093813e871c91eafad740d0f2afe2caf13f641bee9746d28dcade83fd",
    "engine/src/core/profile.cpp":
        "b8df3c5ea64ef19810826e6f824385454e6865b1da48f7f78c878036b1497be8",
    "engine/src/core/spectral.cpp":
        "64bb1e50e021015c08fb8337dbfcc8184df7c8f029c0b4fd5d8ba7aab81ff85c",
    "engine/src/core/colour.cpp":
        "2e507db29568cf798958bb242fb1174303a469ebca072243a30070a76f6b4243",
    "engine/src/core/params.hpp":
        "c691edf469991f8054c9626529333abc58b5371623b1498f68f233dd5514fe10",
    "engine/resources/profiles/kodak_vision3_50d.json":
        "80f1ac75e7f9ccade3728ad659d5f67165a4040083c4b30933339e941e13961d",
    "engine/resources/spektrafilm_constants.bin":
        "f2c06600606fa169171f58b6639d2669f372a2b39ebe9c72e3edeff5f6d7d31d",
}

# key, path, literal substring, absent flag.
ANCHORS = (
    # --- mainline content-pack validation, installation and registry ---
    ("validate_profile_stock_matches_filename",
     "desktop/src-tauri/src/packs/pack_validate.rs",
     'if text(info, "stock") != Some(stem) { return Err("info.stock must match the filename".into()); }',
     False),
    ("validate_profile_ignores_reference_illuminant",
     "desktop/src-tauri/src/packs/pack_validate.rs",
     "reference_illuminant", True),
    ("validate_profile_requires_81_wavelengths",
     "desktop/src-tauri/src/packs/pack_validate.rs",
     'return Err("data.wavelengths must be 380 through 780 nm at 5 nm intervals".into());',
     False),
    ("validate_profile_single_payload",
     "desktop/src-tauri/src/packs/pack_validate.rs",
     '"profile" => payload.len() == 1 && stock_id_of(payload[0]).is_some(),',
     False),
    ("validate_profile_4mib_cap",
     "desktop/src-tauri/src/packs/pack_validate.rs",
     '("profile", _) if stock_id_of(path).is_some() => (MAX_PROFILE, "4 MiB"),',
     False),
    ("install_reads_installed_profile_stocks",
     "desktop/src-tauri/src/packs/pack_install.rs",
     "let installed = installed_profile_stocks(root, &id)?;",
     False),
    ("install_refuses_builtin_profile",
     "desktop/src-tauri/src/packs/pack_install.rs",
     'if builtin_stocks.iter().any(|s| s.eq_ignore_ascii_case(&stem)) {',
     False),
    ("install_refuses_builtin_reason",
     "desktop/src-tauri/src/packs/pack_install.rs",
     'return Err(format!("profile \'{stem}\' is built in; a pack cannot replace it"));',
     False),
    ("install_refuses_other_pack_stock",
     "desktop/src-tauri/src/packs/pack_install.rs",
     "if installed.contains(&stem.to_ascii_lowercase()) {",
     False),
    ("install_refuses_other_pack_stock_reason",
     "desktop/src-tauri/src/packs/pack_install.rs",
     'return Err(format!("profile \'{stem}\' is already provided by an installed pack"));',
     False),
    ("install_same_version_different_bytes",
     "desktop/src-tauri/src/packs/pack_install.rs",
     'if text(old, "sha256") != Some(&sha) {',
     False),
    ("install_same_version_different_bytes_reason",
     "desktop/src-tauri/src/packs/pack_install.rs",
     'return Err(format!("{id} {version} is already installed with different bytes"));',
     False),
    ("install_activation_rule",
     "desktop/src-tauri/src/packs/pack_install.rs",
     "let activate = existing.is_none() || (!existing.is_some_and(is_disabled) &&",
     False),
    ("install_activation_precedence",
     "desktop/src-tauri/src/packs/pack_install.rs",
     "previous.is_some_and(|v| precedence(v, &version).is_lt()));",
     False),
    ("install_commit_sets_active",
     "desktop/src-tauri/src/packs/pack_install.rs",
     'if activate { entry["active"] = json!(version); }',
     False),
    ("install_retains_previous_version",
     "desktop/src-tauri/src/packs/pack_install.rs",
     "installed.push(record.clone());\n    newest_first(installed);",
     False),
    ("install_version_directory",
     "desktop/src-tauri/src/packs/pack_install.rs",
     "let destination = id_dir.join(&version);",
     False),
    ("install_hash_mismatch_reason",
     "desktop/src-tauri/src/packs/pack_install.rs",
     'return Err(format!("\'{}\' hash does not match the manifest", path));',
     False),
    ("install_size_mismatch_reason",
     "desktop/src-tauri/src/packs/pack_install.rs",
     'return Err(format!("\'{}\' is {} bytes, manifest says {expected_size}", path, streamed.size));',
     False),
    ("registry_self_id_allowed_on_update",
     "desktop/src-tauri/src/packs/pack_registry.rs",
     "if id == candidate { continue; } // An update is allowed to retain its own stock id.",
     False),
    ("registry_set_active_signature",
     "desktop/src-tauri/src/packs/pack_registry.rs",
     "pub(super) fn set_active(root: &Path, id: &str, version: Option<&str>) -> Result<(), String> {",
     False),
    ("registry_set_active_requires_known_version",
     "desktop/src-tauri/src/packs/pack_registry.rs",
     "if !valid_version(version) || !known_version(entry, version) {",
     False),
    ("registry_set_active_writes_active_and_disabled",
     "desktop/src-tauri/src/packs/pack_registry.rs",
     'index["packs"][id]["active"] = json!(version);\n    index["packs"][id]["disabled"] = json!(version.is_none());',
     False),
    ("registry_disabled_blocks_usable",
     "desktop/src-tauri/src/packs/pack_registry.rs",
     'if is_disabled(entry) { return Err(format!("pack \'{id}\' is disabled")); }',
     False),
    ("registry_pin_requires_known_version",
     "desktop/src-tauri/src/packs/pack_registry.rs",
     'if text(entry, "active") != Some(version) && !known_version(entry, version) {',
     False),
    ("registry_active_profile_stocks_only_active_version",
     "desktop/src-tauri/src/packs/pack_registry.rs",
     'let Some(version) = text(entry, "active") else { continue; };\n        let Ok(manifest) = installed_manifest_if_usable(root, packs, id, version) else { continue; };\n        if text(&manifest, "kind") == Some("profile") {',
     False),
    ("packs_profile_roots_signature",
     "desktop/src-tauri/src/packs.rs",
     "pub(crate) fn profile_roots(root: &Path, refs: &[PackRefInput]) -> Result<Vec<String>, String> {",
     False),
    ("packs_profile_roots_requires_usable_pin",
     "desktop/src-tauri/src/packs.rs",
     "let Ok(manifest) = installed_manifest_if_usable(root, packs, &r.id, &r.version) else { continue; };",
     False),
    ("packs_profile_roots_profile_kind_and_version_root",
     "desktop/src-tauri/src/packs.rs",
     'if text(&manifest, "kind") != Some("profile") { continue; }\n        let files = root.join(&r.id).join(&r.version).join("files");',
     False),
    ("packs_profile_roots_command",
     "desktop/src-tauri/src/packs.rs",
     "pub fn pack_profile_roots(app: AppHandle, refs: Vec<PackRefInput>) -> Result<Vec<String>, String> {",
     False),
    ("pack_ref_input_only_id_version",
     "desktop/src-tauri/src/packs.rs",
     "pub struct PackRefInput {\n    pub id: String,\n    pub version: String,\n}",
     False),
    # --- mainline desktop selection, pin and session reload ---
    ("desktop_reload_profile_key_change",
     "desktop/src/state/sessionRuntime.ts",
     "const reloadProfiles = key !== sync.configuredProfileRefKey;",
     False),
    ("desktop_reload_sets_roots_before_params",
     "desktop/src/state/sessionRuntime.ts",
     "await hostPort().setProfileRoots?.(roots);",
     False),
    ("desktop_reload_sends_both_stocks",
     "desktop/src/state/sessionRuntime.ts",
     "Object.assign(d.delta, { film_stock: want.filmStock, print_stock: want.printStock });",
     False),
    ("desktop_reload_same_name_comment",
     "desktop/src/state/sessionRuntime.ts",
     "// negatives, so a same-name version pin can't take the reprint path.",
     False),
    ("desktop_render_full_guards_profile_key",
     "desktop/src/state/sessionRuntime.ts",
     "if (s.stalePacks.length || (refs.length && sync.configuredProfileRefKey !== profileRefKey(refs))) return;",
     False),
    ("desktop_develop_resolves_pinned_refs",
     "desktop/src/state/session.ts",
     "const refs = profileRefs(get().sidecar);\n  const { roots, missing } = await resolveProfileRoots(refs);\n  if (gen !== frameOpen.current) return;\n  if (missing.length) { reportStaleProfiles(missing); return; }\n  if (get().stalePacks.length) set({ stalePacks: [] });\n  await hostPort().setProfileRoots?.(roots);",
     False),
    ("desktop_relink_reopens_same_selection",
     "desktop/src/state/session.ts",
     "if (profileRelinked && get().selection === s.selection) await select(s.selection, { externalReload: true });",
     False),
    ("desktop_resolve_profile_roots_per_ref",
     "desktop/src/state/session.ts",
     "const [root] = await packPort().profileRoots([ref]);",
     False),
    ("desktop_pack_refresh_clears_profile_key",
     "desktop/src/state/session.ts",
     "renderSync.configuredProfileRefKey = null;",
     False),
    ("desktop_stock_commit_derives_pack_refs",
     "desktop/src/state/filmActions.ts",
     "const derived = packRefsFor(edge.params, get().catalog);",
     False),
    ("desktop_stock_commit_keeps_unchanged_pin",
     "desktop/src/state/filmActions.ts",
     "if (edge.params.filmStock === s.sidecar.params.filmStock && edge.packs?.film) packs.film = edge.packs.film;",
     False),
    ("desktop_select_film_stock_uses_catalog_recipe",
     "desktop/src/state/filmActions.ts",
     "commit(stockRecipe(s.sidecar, filmStock, s.catalog, keepPaper));",
     False),
    ("desktop_pack_refs_use_catalog_pack",
     "desktop/src/shared/packRefs.ts",
     "const film = stockOf(catalog, params.filmStock)?.pack;\n  const print = stockOf(catalog, params.printStock)?.pack;",
     False),
    ("desktop_test_reload_same_stock_id",
     "desktop/src/state/session-film-stage.test.ts",
     "it('rebuilds live film and print from new roots when a profile version changes without changing the stock id',",
     False),
    ("desktop_test_reload_both_stocks",
     "desktop/src/state/session-film-stage.test.ts",
     "film_stock: packed.id, print_stock: sidecar.params.printStock,",
     False),
    ("desktop_test_exact_pin_available",
     "desktop/src/state/session-film-stage.test.ts",
     "it('develops an available exact profile pin without an active catalogue row',",
     False),
    ("desktop_test_exact_pin_missing",
     "desktop/src/state/session-film-stage.test.ts",
     "it('does not develop an unavailable exact profile pin or replace it',",
     False),
    ("desktop_test_new_roots_before_stock",
     "desktop/src/state/session-film-stage.test.ts",
     "it('uses newly selected pack roots before sending the stock to the live host',",
     False),
    ("agent_workspace_profile_roots_command",
     "desktop/agent/workspace.ts",
     "profileRoots: (refs) => this.files.call<string[]>('profile_roots', { refs }),",
     False),
    ("agent_render_profile_roots_registry",
     "desktop/src-tauri/src/agent/render.rs",
     "let roots = packs::profile_roots(&root.join(\"Packs\"), &pins).map_err(Failure::refused)?;",
     False),
    ("agent_files_profile_roots_registry",
     "desktop/src-tauri/src/agent_files.rs",
     "Ok(json!(packs::profile_roots(&root.join(\"Packs\"), &refs)?))",
     False),
    # --- mainline host: one process, one engine, per-request roots ---
    ("host_one_process_per_app",
     "desktop/src-tauri/src/host.rs",
     "//! One `clearroll-host` per app.",
     False),
    ("host_stores_profile_roots",
     "desktop/src-tauri/src/host.rs",
     "profile_roots: Mutex<Vec<String>>,",
     False),
    ("host_set_profile_roots",
     "desktop/src-tauri/src/host.rs",
     "pub fn set_profile_roots(&self, roots: Vec<String>) {",
     False),
    ("host_injects_stored_roots_when_absent",
     "desktop/src-tauri/src/host.rs",
     'if !object.contains_key("profile_roots") {',
     False),
    ("host_applies_roots_on_every_request",
     "engine/host/main.cpp",
     "g.apply_profile_roots(q.params);",
     False),
    ("host_engine_created_once",
     "engine/host/main.cpp",
     "g.engine = spk_engine_create(resources.c_str(), nullptr);",
     False),
    ("host_apply_profile_roots_calls_engine",
     "engine/host/host_context.cpp",
     "void HostContext::apply_profile_roots(const Json& params) {",
     False),
    ("host_apply_profile_roots_api",
     "engine/host/host_context.cpp",
     "spk_engine_set_profile_roots(engine, raw.data(), raw.size());",
     False),
    # --- mainline engine: engine-level setup_cache and key omission ---
    ("engine_has_profile_roots",
     "engine/src/pipeline/engine.cpp",
     "    std::vector<std::string> profile_roots;",
     False),
    ("engine_has_setup_cache_member",
     "engine/src/pipeline/engine.cpp",
     "    SetupCache setup_cache;",
     False),
    ("engine_set_profile_roots_only_replaces_roots",
     "engine/src/pipeline/engine.cpp",
     "void spk_engine_set_profile_roots(spk_engine* engine, const char* const* roots, size_t count) {",
     False),
    ("engine_set_params_reloads_profile_from_roots",
     "engine/src/pipeline/engine.cpp",
     "engine->neutral_filters, fresh, error, &engine->profile_roots)) {",
     False),
    ("engine_rebuild_uses_engine_setup_cache",
     "engine/src/pipeline/engine.cpp",
     "auto pipeline = std::make_unique<Pipeline>(engine->gpu, &engine->colour, &engine->blob,\n                                                   &engine->setup_cache);",
     False),
    ("engine_setup_cache_never_cleared",
     "engine/src/pipeline/engine.cpp",
     "setup_cache.clear", True),
    ("engine_setup_cache_never_reassigned",
     "engine/src/pipeline/engine.cpp",
     "setup_cache =", True),
    ("setup_cache_key_signature",
     "engine/src/core/setup_cache.cpp",
     "std::string tc_lut_key(const Profile& film, const SettingsParams& settings,",
     False),
    ("setup_cache_key_stock",
     "engine/src/core/setup_cache.cpp",
     "    std::string key = film.info.stock;",
     False),
    ("setup_cache_key_sensitivity",
     "engine/src/core/setup_cache.cpp",
     "    key += digest(sensitivity.data(), sensitivity.size());",
     False),
    ("setup_cache_key_window_params",
     "engine/src/core/setup_cache.cpp",
     "    if (!film.data.adaptation_window_params.empty())",
     False),
    ("setup_cache_key_surface_params",
     "engine/src/core/setup_cache.cpp",
     "    if (!film.data.adaptation_surface_params.empty())",
     False),
    ("setup_cache_key_ignores_reference_illuminant",
     "engine/src/core/setup_cache.cpp",
     "reference_illuminant", True),
    ("setup_cache_four_slots",
     "engine/src/core/setup_cache.hpp",
     "static constexpr size_t kMaxLuts = 4;",
     False),
    ("setup_cache_evicts_oldest",
     "engine/src/core/setup_cache.cpp",
     "if (luts_.size() > kMaxLuts) luts_.pop_back();",
     False),
    ("setup_cache_lru_rotate",
     "engine/src/core/setup_cache.cpp",
     "if (i != 0) std::rotate(luts_.begin(), luts_.begin() + long(i), luts_.begin() + long(i) + 1);",
     False),
    ("pipeline_fetches_cached_table",
     "engine/src/pipeline/pipeline.cpp",
     "if (!cache_->tc_lut(*colour_, *blob_, film, params_.settings,",
     False),
    ("pipeline_matrix_uses_current_reference_illuminant",
     "engine/src/pipeline/pipeline.cpp",
     "if (!tc_b_matrix(*colour_, *blob_, params_.io.input_color_space,\n                         film.info.reference_illuminant, m, error)) return false;",
     False),
    ("pipeline_keeps_cached_table_host_copy",
     "engine/src/pipeline/pipeline.cpp",
     "tc_lut_host_ = *lut;",
     False),
    ("pipeline_keeps_current_matrix_host_copy",
     "engine/src/pipeline/pipeline.cpp",
     "tc_b_host_ = m;",
     False),
    # --- mainline profile loader, baked illuminants and default camera ---
    ("profile_reference_default_d55",
     "engine/src/core/profile.cpp",
     'info.reference_illuminant = str_or(in, "reference_illuminant", "D55");',
     False),
    ("profile_reads_bundled_first",
     "engine/src/core/profile.cpp",
     'if (read_json(resources_dir + "/profiles/" + stock + ".json", root, error)) return true;',
     False),
    ("profile_reads_extra_root_files_profiles",
     "engine/src/core/profile.cpp",
     'if (read_json(dir + "/profiles/" + stock + ".json", root, ignored)) return true;',
     False),
    ("profile_reads_extra_root_direct",
     "engine/src/core/profile.cpp",
     'if (read_json(dir + "/" + stock + ".json", root, ignored)) return true;',
     False),
    ("hanatos_sensitivity_early_return_without_filter",
     "engine/src/core/hanatos.cpp",
     "if (!(camera.filter_uv[0] > 0.0 || camera.filter_ir[0] > 0.0)) return true;",
     False),
    ("hanatos_filter_uses_reference_illuminant",
     "engine/src/core/hanatos.cpp",
     "if (!standard_illuminant(colour, blob, film.info.reference_illuminant, light, error)) return false;",
     False),
    ("hanatos_window_uses_reference_illuminant",
     "engine/src/core/hanatos.cpp",
     "if (!standard_illuminant(colour, blob, film.info.reference_illuminant, illuminant, error)) return false;",
     False),
    ("hanatos_tc_b_matrix_signature",
     "engine/src/core/hanatos.cpp",
     "bool tc_b_matrix(const Colour& colour, const Blob& blob, const std::string& color_space,\n                 const std::string& reference_illuminant, Mat3& out, std::string& error) {",
     False),
    ("hanatos_filter_loop",
     "engine/src/core/hanatos.cpp",
     "for (const CameraFilter& f : kCameraFilters) {",
     False),
    ("hanatos_filter_matches_known_name",
     "engine/src/core/hanatos.cpp",
     "if (camera.filter != f.name) continue;",
     False),
    ("camera_default_filter_empty",
     "engine/src/core/params.hpp",
     "    std::string filter;",
     False),
    ("camera_default_uv_zero_strength",
     "engine/src/core/params.hpp",
     "    double filter_uv[3] = {0.0, 410.0, 8.0};",
     False),
    ("camera_default_ir_zero_strength",
     "engine/src/core/params.hpp",
     "    double filter_ir[3] = {0.0, 675.0, 15.0};",
     False),
    ("camera_default_window_on",
     "engine/src/core/params.hpp",
     "    bool apply_hanatos2025_adaptation_window = true;",
     False),
    ("camera_default_surface_off",
     "engine/src/core/params.hpp",
     "    bool apply_hanatos2025_adaptation_surface = false;",
     False),
    ("camera_default_blur_zero",
     "engine/src/core/params.hpp",
     "    double spectral_gaussian_blur = 0.0;",
     False),
    ("camera_default_compress_on",
     "engine/src/core/params.hpp",
     'struct GamutCompressSpec {\n    bool active = true;\n    std::string algorithm = "xy";',
     False),
    ("spectral_unknown_illuminant_fails",
     "engine/src/core/spectral.cpp",
     "if (!colour.illuminant_values(type, out, error)) return false;",
     False),
    ("spectral_alias_T_incandescent",
     "engine/src/core/spectral.cpp",
     '} else if (type == "T") {\n        if (!colour.illuminant_values("Incandescent", out, error)) return false;',
     False),
    ("spectral_alias_K75P_kinoton",
     "engine/src/core/spectral.cpp",
     '} else if (type == "K75P") {\n        if (!colour.illuminant_values("Kinoton 75P", out, error)) return false;',
     False),
    ("spectral_blackbody_prefix",
     "engine/src/core/spectral.cpp",
     "if (type.size() > 2 && type[0] == 'B' && type[1] == 'B') {",
     False),
    ("params_known_illuminant_aliases",
     "engine/src/core/params.cpp",
     'if (name == "T" || name == "K75P" || name == "TH-KG3" || name == "TH-KG3-L") return true;',
     False),
    ("profile_derived_from_alias_branch",
     "engine/src/core/profile.cpp",
     'if (!root.at("derived_from").is_string()) {',
     False),
    ("colour_unknown_illuminant_message",
     "engine/src/core/colour.cpp",
     'error = "no baked illuminant \'" + name + "\'; baked: " + known +',
     False),
)


def git(repo: Path, *args: str) -> bytes:
    # Restoring os.environ in a test can drop empty values from the native
    # Windows environment. Git requires every indexed setting, including blanks.
    return subprocess.check_output(["git", "-C", str(repo), *args], env=os.environ.copy())


def git_show(repo: Path, path: str, rev: str = MAINLINE) -> bytes:
    return git(repo, "show", f"{rev}:{path}")


def _source_text(repo: Path, path: str, overrides: dict[str, str] | None) -> tuple[str | None, str | None]:
    if overrides is not None and path in overrides:
        return overrides[path], None
    try:
        raw = git_show(repo, path)
    except subprocess.CalledProcessError:
        return None, "missing blob"
    text = raw.decode("utf-8")
    return text.replace("\r\n", "\n").replace("\r", "\n"), None


def audit(repo: Path | str | None = None, overrides: dict[str, str] | None = None) -> dict:
    repo = Path(repo) if repo is not None else ROOT
    commit = git(repo, "rev-parse", "--verify", f"{MAINLINE}^{{commit}}").decode().strip()
    if commit != MAINLINE:
        raise ValueError(f"mainline commit mismatch: {commit}")
    raw_cache: dict[str, bytes | None] = {}
    text_cache: dict[str, str | None] = {}

    def load_text(path: str) -> tuple[str | None, str | None]:
        if overrides is not None and path in overrides:
            return overrides[path], None
        if path not in text_cache:
            if path not in raw_cache:
                try:
                    raw_cache[path] = git_show(repo, path)
                except subprocess.CalledProcessError:
                    raw_cache[path] = None
            raw = raw_cache[path]
            if raw is None:
                text_cache[path] = None
            else:
                text_cache[path] = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        return text_cache[path], (None if text_cache[path] is not None else "missing blob")

    anchors = []
    missing = []
    for key, path, needle, absent in ANCHORS:
        text, error = load_text(path)
        if text is None:
            item = {"key": key, "path": path, "found": False, "absent": absent,
                    "count": 0, "lines": [], "error": error}
        else:
            count = text.count(needle)
            lines = []
            if count:
                start = 0
                while True:
                    index = text.find(needle, start)
                    if index < 0:
                        break
                    lines.append(text.count("\n", 0, index) + 1)
                    start = index + max(1, len(needle))
            found = (count == 0) if absent else (count >= 1)
            item = {"key": key, "path": path, "found": found, "absent": absent,
                    "count": count, "lines": lines}
        anchors.append(item)
        if not item["found"]:
            missing.append(key)
    hashes = {}
    hash_errors = []
    if overrides is None:
        for path, expected in SOURCE_SHA256.items():
            if path not in raw_cache:
                try:
                    raw_cache[path] = git_show(repo, path)
                except subprocess.CalledProcessError:
                    raw_cache[path] = None
            raw = raw_cache[path]
            actual = hashlib.sha256(raw).hexdigest() if raw is not None else None
            hashes[path] = actual
            if actual != expected:
                hash_errors.append(path)
    return {
        "format": FORMAT,
        "mainline": MAINLINE,
        "all_found": not missing and not hash_errors,
        "missing": missing,
        "hash_errors": hash_errors,
        "anchors": anchors,
        "hashes": hashes,
    }


def scope_identity(repo: Path | str | None = None) -> dict:
    """Record which audited mainline files also match research HEAD."""
    repo = Path(repo) if repo is not None else ROOT
    paths = [
        "engine/src/core",
        "engine/src/pipeline/pipeline.cpp",
        "desktop/src-tauri/src/packs",
        "desktop/src-tauri/src/packs.rs",
    ]
    names = git(repo, "diff", "--name-only", MAINLINE, RESEARCH, "--", *paths).decode().splitlines()
    desktop_host_paths = [
        "desktop/src/state/session.ts",
        "desktop/src/state/sessionRuntime.ts",
        "desktop/src/state/filmActions.ts",
        "desktop/src/shared/packRefs.ts",
        "desktop/src-tauri/src/host.rs",
        "engine/host/main.cpp",
        "engine/host/host_context.cpp",
    ]
    desktop_names = git(repo, "diff", "--name-only", MAINLINE, RESEARCH, "--", *desktop_host_paths).decode().splitlines()
    return {"format": "cr396-stage2-white-route-scope-v1",
            "mainline": MAINLINE, "research": RESEARCH,
            "paths": paths, "different_files": names, "identical": not names,
            "desktop_host_paths": desktop_host_paths,
            "desktop_host_different": desktop_names}


def baked_illuminants(repo: Path | str | None = None) -> dict:
    repo = Path(repo) if repo is not None else ROOT
    raw = git_show(repo, "engine/resources/spektrafilm_constants.bin")
    text = raw.decode("latin1")
    keys = sorted(set(re.findall(r"colour/(?:sd_illuminant|sd_light_source)/[A-Za-z0-9 _-]+", text)))
    names = sorted(key.rsplit("/", 1)[1] for key in keys)
    expected = ["A", "D50", "D55", "D65", "D75", "E", "Incandescent", "Kinoton 75P"]
    return {
        "format": "cr396-stage2-white-route-illuminants-v1",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "keys": keys,
        "names": names,
        "has_d55": "D55" in names,
        "has_d65": "D65" in names,
        "has_d99": "D99" in names,
        "expected_present": all(name in names for name in expected),
        "no_extra": sorted(names) == sorted(expected),
    }


def builtin_stocks(repo: Path | str | None = None) -> list[str]:
    repo = Path(repo) if repo is not None else ROOT
    names = []
    for directory in ("engine/resources/profiles", "engine/resources_product/profiles"):
        listing = git(repo, "ls-tree", "-r", "--name-only", MAINLINE, directory).decode().splitlines()
        for path in listing:
            leaf = path.rsplit("/", 1)[-1]
            if leaf.endswith(".json"):
                names.append(leaf[:-5])
    return sorted(set(names))
