// ai_runtime.cpp -- centralized ONNX Runtime session pool, idle VRAM eviction,
// and Tier-2 worker coordination for ClearRoll's host.
#include "ai/ai_runtime.hpp"
#include "subject_outcome.hpp"

#include <algorithm>
#include <cstdlib>

namespace spkhost::ai {

AiRuntime& AiRuntime::instance() {
    static AiRuntime runtime;
    return runtime;
}

std::shared_ptr<AiRuntime::TaskEntry> AiRuntime::get_or_create_entry_locked(const std::string& task) {
    auto it = tasks_.find(task);
    if (it != tasks_.end()) return it->second;
    auto entry = std::make_shared<TaskEntry>();
    entry->spec.task = task;
    tasks_.emplace(task, entry);
    return entry;
}

void AiRuntime::configure_resources(const std::string& resources_dir) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (resources_dir_.empty()) resources_dir_ = resources_dir;
}

void AiRuntime::configure_runtime_dir(const std::string& runtime_dir) {
    std::lock_guard<std::mutex> lock(mutex_);
    runtime_dir_ = runtime_dir;
}

void AiRuntime::configure_smart_worker(const std::string& worker_path) {
    std::string effective_model;
    std::string effective_cli;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        smart_worker_path_ = worker_path;
        effective_model = !smart_override_model_path_.empty() ? smart_override_model_path_ : smart_pack_model_path_;
        effective_cli = !smart_override_cli_path_.empty() ? smart_override_cli_path_ : smart_pack_cli_path_;
    }
    smart_worker_.configure(worker_path, effective_model);
    smart_worker_.configure_cli(effective_cli);
}

void AiRuntime::configure_runtime(const AiRuntimeConfig& cfg) {
    bool reset_ort_sessions = false;
    std::vector<std::shared_ptr<TaskEntry>> snapshot;
    std::string worker_path;
    std::string effective_model;
    std::string effective_cli;
    bool update_worker = false;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!cfg.ep_preference.empty()) {
            const std::string norm = OrtSessionWrapper::normalize_ep(cfg.ep_preference);
            if (norm != ep_preference_) {
                ep_preference_ = norm;
                reset_ort_sessions = true;
            }
        }
        if (cfg.idle_timeout_secs >= 0) {
            idle_timeout_secs_ = cfg.idle_timeout_secs == 0 ? 0 : std::clamp(cfg.idle_timeout_secs, 1, 86400);
        }
        if (cfg.device_id >= -1 && cfg.device_id <= 15 && cfg.device_id != device_id_) {
            device_id_ = cfg.device_id;
            reset_ort_sessions = true;
        }
        if (cfg.intra_threads >= -1 && cfg.intra_threads <= 256 && cfg.intra_threads != intra_threads_) {
            intra_threads_ = cfg.intra_threads;
            reset_ort_sessions = true;
        }
        if (!cfg.smart_worker_path.empty() && cfg.smart_worker_path != smart_worker_path_) {
            smart_worker_path_ = cfg.smart_worker_path;
            update_worker = true;
        }
        if (cfg.update_smart_cli) {
            smart_override_cli_path_ = cfg.smart_cli_path;
            update_worker = true;
        }
        if (cfg.update_smart_model) {
            smart_override_model_path_ = cfg.smart_model_path;
            update_worker = true;
        }
        worker_path = smart_worker_path_;
        effective_model = !smart_override_model_path_.empty() ? smart_override_model_path_ : smart_pack_model_path_;
        effective_cli = !smart_override_cli_path_.empty() ? smart_override_cli_path_ : smart_pack_cli_path_;
        if (reset_ort_sessions) {
            snapshot.reserve(tasks_.size());
            for (const auto& kv : tasks_) snapshot.push_back(kv.second);
        }
    }
    if (reset_ort_sessions) {
        for (const auto& entry : snapshot) {
            std::lock_guard<std::mutex> run_lock(entry->run_mutex);
            if (entry->session) {
                entry->session->release();
                entry->session.reset();
                entry->last_status = entry->has_spec ? "reconfigured (reopen pending)" : "not configured";
            }
        }
        subject_detail::bump_generation();
    }
    if (update_worker) {
        smart_worker_.configure(worker_path, effective_model);
        smart_worker_.configure_cli(effective_cli);
    }
}

void AiRuntime::set_task_model(const AiModelSpec& spec) {
    if (spec.task.empty()) return;
    if (spec.model_path.empty()) {
        clear_task_model(spec.task);
        return;
    }

    std::shared_ptr<TaskEntry> entry;
    bool is_smart = spec.task == "inpaint-smart" || spec.backend == "sd-worker";
    {
        std::lock_guard<std::mutex> lock(mutex_);
        entry = get_or_create_entry_locked(spec.task);
    }

    {
        std::lock_guard<std::mutex> run_lock(entry->run_mutex);
        const bool unchanged = entry->has_spec &&
            entry->spec.model_path == spec.model_path &&
            entry->spec.backend == (spec.backend.empty() ? std::string("onnx") : spec.backend) &&
            entry->spec.runtime_dir == spec.runtime_dir &&
            entry->spec.input_size == spec.input_size &&
            entry->spec.has_norm == spec.has_norm &&
            entry->spec.mean == spec.mean &&
            entry->spec.std == spec.std &&
            entry->spec.activation == spec.activation;
        entry->spec = spec;
        if (entry->spec.backend.empty()) entry->spec.backend = "onnx";
        entry->has_spec = true;
        // Keep a healthy open session for an unchanged spec, but an explicit
        // reconfigure must clear a failed attempt latch so a fixed file at the
        // same path can be tried again.
        const bool retry_failed = entry->session && !entry->session->is_open();
        if ((!unchanged || retry_failed) && entry->session) {
            entry->session->release();
            entry->session.reset();
        }
        if (!unchanged || retry_failed) subject_detail::bump_generation();
        if (!entry->session) {
            entry->last_status = entry->spec.task + " model updated";
        }
    }

    if (is_smart) {
        std::string effective_model;
        std::string effective_cli;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            smart_pack_model_path_ = spec.model_path;
            smart_pack_cli_path_ = spec.cli_path;
            effective_model = !smart_override_model_path_.empty() ? smart_override_model_path_ : smart_pack_model_path_;
            effective_cli = !smart_override_cli_path_.empty() ? smart_override_cli_path_ : smart_pack_cli_path_;
        }
        smart_worker_.set_default_model(effective_model);
        smart_worker_.configure_cli(effective_cli);
    }
}

void AiRuntime::clear_task_model(const std::string& task) {
    if (task.empty()) return;
    std::shared_ptr<TaskEntry> entry;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = tasks_.find(task);
        if (it != tasks_.end()) entry = it->second;
    }
    if (entry) {
        std::lock_guard<std::mutex> run_lock(entry->run_mutex);
        entry->has_spec = false;
        entry->spec = AiModelSpec{};
        entry->spec.task = task;
        if (entry->session) {
            entry->session->release();
            entry->session.reset();
        }
        entry->last_status = task + " model cleared";
        subject_detail::bump_generation();
    }
    if (task == "inpaint-smart") {
        std::string effective_model;
        std::string effective_cli;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            smart_pack_model_path_.clear();
            smart_pack_cli_path_.clear();
            effective_model = smart_override_model_path_;
            effective_cli = smart_override_cli_path_;
        }
        smart_worker_.set_default_model(effective_model);
        smart_worker_.configure_cli(effective_cli);
        if (effective_model.empty()) {
            smart_worker_.shutdown();
        }
    }
}

void AiRuntime::apply_models_config(const std::vector<AiModelSpec>& specs,
                                    const std::string& runtime_dir,
                                    const std::string& worker_path) {
    if (!runtime_dir.empty()) configure_runtime_dir(runtime_dir);
    if (!worker_path.empty()) configure_smart_worker(worker_path);

    std::vector<std::string> existing_tasks;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        existing_tasks.reserve(tasks_.size());
        for (const auto& kv : tasks_) existing_tasks.push_back(kv.first);
    }

    for (const auto& task : existing_tasks) {
        const bool keep = std::any_of(specs.begin(), specs.end(), [&](const AiModelSpec& s) {
            return s.task == task && !s.model_path.empty();
        });
        if (!keep) clear_task_model(task);
    }

    for (const auto& spec : specs) {
        if (!spec.task.empty() && !spec.model_path.empty()) {
            set_task_model(spec);
        }
    }
}

bool AiRuntime::has_task_model(const std::string& task) const {
    std::shared_ptr<TaskEntry> entry;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = tasks_.find(task);
        if (it == tasks_.end()) return false;
        entry = it->second;
    }
    std::lock_guard<std::mutex> run_lock(entry->run_mutex);
    return entry->has_spec && !entry->spec.model_path.empty();
}

bool AiRuntime::task_model_spec(const std::string& task, AiModelSpec& out) const {
    std::shared_ptr<TaskEntry> entry;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = tasks_.find(task);
        if (it == tasks_.end()) return false;
        entry = it->second;
    }
    std::lock_guard<std::mutex> run_lock(entry->run_mutex);
    if (!entry->has_spec || entry->spec.model_path.empty()) return false;
    out = entry->spec;
    return true;
}

std::string AiRuntime::task_model_path(const std::string& task) const {
    std::shared_ptr<TaskEntry> entry;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = tasks_.find(task);
        if (it == tasks_.end()) return {};
        entry = it->second;
    }
    std::lock_guard<std::mutex> run_lock(entry->run_mutex);
    return entry->has_spec ? entry->spec.model_path : std::string{};
}

std::string AiRuntime::task_backend(const std::string& task) const {
    std::shared_ptr<TaskEntry> entry;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = tasks_.find(task);
        if (it == tasks_.end()) return task == "inpaint-smart" ? std::string("sd-worker") : std::string("onnx");
        entry = it->second;
    }
    std::lock_guard<std::mutex> run_lock(entry->run_mutex);
    if (entry->has_spec && !entry->spec.backend.empty()) return entry->spec.backend;
    return task == "inpaint-smart" ? std::string("sd-worker") : std::string("onnx");
}

std::string AiRuntime::effective_ep_preference() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return ep_preference_.empty() ? OrtSessionWrapper::default_ep_request() : ep_preference_;
}

int AiRuntime::effective_device_id() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return device_id_ >= 0 ? device_id_ : OrtSessionWrapper::default_device_id();
}

int AiRuntime::effective_intra_threads() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return intra_threads_ > 0 ? intra_threads_ : OrtSessionWrapper::default_intra_threads();
}

std::string AiRuntime::task_failure_reason(const std::string& task) const {
    std::shared_ptr<TaskEntry> entry;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = tasks_.find(task);
        if (it == tasks_.end()) return {};
        entry = it->second;
    }
    std::lock_guard<std::mutex> run_lock(entry->run_mutex);
    if (!entry->session) return {};
    return entry->session->failure_reason();
}

std::string AiRuntime::task_status(const std::string& task) const {
    std::shared_ptr<TaskEntry> entry;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = tasks_.find(task);
        if (it == tasks_.end()) return "not configured";
        entry = it->second;
    }
    std::lock_guard<std::mutex> run_lock(entry->run_mutex);
    if (entry->session) return entry->session->status();
    return entry->last_status;
}

std::string AiRuntime::resources_dir() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return resources_dir_;
}

bool AiRuntime::ensure_entry_open_locked(const std::string& task,
                                         TaskEntry& entry,
                                         const std::string& resources,
                                         const std::string& global_runtime_dir,
                                         const FallbackResolver& fallback_resolver,
                                         std::string& error) {
    if (entry.session && entry.session->attempted()) {
        if (!entry.session->is_open()) {
            error = entry.session->status();
            entry.last_status = error;
            return false;
        }
        return true;
    }

    if (entry.has_spec && entry.spec.backend == "sd-worker") {
        error = "task '" + task + "' uses sd-worker backend, not ONNX Runtime";
        entry.last_status = error;
        return false;
    }

    std::string model_path = entry.has_spec ? entry.spec.model_path : std::string{};
    if (model_path.empty() && fallback_resolver) {
        model_path = fallback_resolver(resources);
    }
    if (model_path.empty()) {
        error = "no model configured for task '" + task + "'";
        entry.last_status = error;
        return false;
    }

    if (!entry.session) entry.session = std::make_unique<OrtSessionWrapper>();

    OrtSessionConfig cfg;
    cfg.model_path = model_path;
    cfg.resources_dir = resources;
    cfg.runtime_dir = !entry.spec.runtime_dir.empty() ? entry.spec.runtime_dir : global_runtime_dir;
    cfg.ep_request = effective_ep_preference();
    cfg.allow_fallback = true;
    cfg.intra_threads = effective_intra_threads();
    cfg.device_id = effective_device_id();
    cfg.log_tag = "clearroll-" + task;

    if (!entry.session->open(cfg, error)) {
        entry.last_status = entry.session->status().empty() ? error : entry.session->status();
        return false;
    }
    entry.last_status = entry.session->status();
    return true;
}

bool AiRuntime::ensure_ort_session(const std::string& task,
                                   const FallbackResolver& fallback_resolver,
                                   std::string& error) {
    std::shared_ptr<TaskEntry> entry;
    std::string resources;
    std::string runtime_dir;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        entry = get_or_create_entry_locked(task);
        resources = resources_dir_;
        runtime_dir = runtime_dir_;
    }
    std::lock_guard<std::mutex> run_lock(entry->run_mutex);
    return ensure_entry_open_locked(task, *entry, resources, runtime_dir, fallback_resolver, error);
}

bool AiRuntime::with_ort_session(const std::string& task,
                                 const FallbackResolver& fallback_resolver,
                                 const std::function<bool(OrtSessionWrapper&, std::string& error)>& fn,
                                 std::string& error) {
    std::shared_ptr<TaskEntry> entry;
    std::string resources;
    std::string runtime_dir;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        entry = get_or_create_entry_locked(task);
        resources = resources_dir_;
        runtime_dir = runtime_dir_;
    }
    std::lock_guard<std::mutex> run_lock(entry->run_mutex);
    if (!ensure_entry_open_locked(task, *entry, resources, runtime_dir, fallback_resolver, error)) {
        return false;
    }
    const bool ok = fn(*entry->session, error);
    entry->last_status = entry->session->status();
    return ok;
}

std::chrono::seconds AiRuntime::default_idle_timeout() const {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (idle_timeout_secs_ >= 0) return std::chrono::seconds(idle_timeout_secs_);
    }
    const char* env = std::getenv("CLEARROLL_AI_IDLE_SECS");
    if (env && *env) {
        char* end = nullptr;
        const unsigned long parsed = std::strtoul(env, &end, 10);
        if (end != env && *end == '\0' && parsed <= 86400) {
            return std::chrono::seconds(parsed);
        }
    }
    return std::chrono::seconds(90);
}

bool AiRuntime::unload_task(const std::string& task) {
    std::shared_ptr<TaskEntry> entry;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        auto it = tasks_.find(task);
        if (it == tasks_.end()) return false;
        entry = it->second;
    }
    bool released = false;
    {
        std::lock_guard<std::mutex> run_lock(entry->run_mutex);
        if (entry->session) {
            if (entry->session->is_open() || entry->session->attempted()) released = true;
            entry->session->release();
            entry->session.reset();
            entry->last_status = entry->has_spec ? "unloaded (idle)" : "not configured";
        }
    }
    if (task == "inpaint-smart") {
        if (smart_worker_.is_running()) released = true;
        smart_worker_.shutdown();
    }
    return released;
}

size_t AiRuntime::unload_idle() {
    const auto timeout = default_idle_timeout();
    if (timeout <= std::chrono::seconds::zero()) return 0;
    return unload_idle(timeout);
}

size_t AiRuntime::unload_idle(std::chrono::seconds max_idle) {
    std::vector<std::shared_ptr<TaskEntry>> snapshot;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        snapshot.reserve(tasks_.size());
        for (const auto& kv : tasks_) snapshot.push_back(kv.second);
    }

    size_t unloaded = 0;
    const auto now = OrtSessionWrapper::Clock::now();
    for (const auto& entry : snapshot) {
        std::lock_guard<std::mutex> run_lock(entry->run_mutex);
        if (!entry->session) continue;
        const auto last = entry->session->last_used();
        const bool expired = max_idle <= std::chrono::seconds::zero() ||
                             (last != OrtSessionWrapper::Clock::time_point{} && (now - last) >= max_idle);
        if (expired) {
            if (entry->session->is_open() || entry->session->attempted()) ++unloaded;
            entry->session->release();
            entry->session.reset();
            entry->last_status = entry->has_spec ? "unloaded (idle)" : "not configured";
        }
    }
    if (smart_worker_.is_running()) {
        smart_worker_.unload_if_idle(max_idle);
        if (!smart_worker_.is_running()) ++unloaded;
    }
    return unloaded;
}

size_t AiRuntime::unload_all() {
    return unload_idle(std::chrono::seconds::zero());
}

spk::Json AiRuntime::capabilities_json() const {
    const OrtDllInfo dll = OrtDllLoader::instance().info();
    std::vector<std::pair<std::string, std::shared_ptr<TaskEntry>>> snapshot;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        snapshot.reserve(tasks_.size());
        for (const auto& kv : tasks_) snapshot.emplace_back(kv.first, kv.second);
    }
    std::vector<std::string> configured;
    for (const auto& item : snapshot) {
        std::lock_guard<std::mutex> run_lock(item.second->run_mutex);
        if (item.second->has_spec && !item.second->spec.model_path.empty()) {
            configured.push_back(item.first);
        }
    }
    spk::Json out = spk::Json::object();
    out.set("ort_loaded", spk::Json(dll.loaded));
    if (!dll.version.empty()) out.set("ort_version", spk::Json(dll.version));
    spk::Json avail = spk::Json::array();
    for (const auto& p : dll.available_providers) avail.push(spk::Json(p));
    out.set("available_providers", std::move(avail));
    out.set("ep_preference", spk::Json(effective_ep_preference()));
    out.set("idle_timeout_secs", spk::Json(double(default_idle_timeout().count())));
    out.set("device_id", spk::Json(double(effective_device_id())));
    out.set("intra_threads", spk::Json(double(effective_intra_threads())));
    spk::Json arr = spk::Json::array();
    for (const auto& t : configured) arr.push(spk::Json(t));
    out.set("configured_tasks", std::move(arr));
    out.set("smart_worker_configured", spk::Json(smart_worker_.is_configured()));
    return out;
}

spk::Json AiRuntime::status_json() const {
    const OrtDllInfo dll = OrtDllLoader::instance().info();
    std::vector<std::pair<std::string, std::shared_ptr<TaskEntry>>> snapshot;
    {
        std::lock_guard<std::mutex> lock(mutex_);
        snapshot.reserve(tasks_.size());
        for (const auto& kv : tasks_) snapshot.emplace_back(kv.first, kv.second);
    }

    spk::Json tasks = spk::Json::object();
    for (const auto& kv : snapshot) {
        const auto& entry = kv.second;
        std::lock_guard<std::mutex> run_lock(entry->run_mutex);
        spk::Json item = spk::Json::object();
        const bool loaded = entry->session && entry->session->is_open();
        item.set("configured", spk::Json(entry->has_spec && !entry->spec.model_path.empty()));
        item.set("loaded", spk::Json(loaded));
        item.set("available", spk::Json(loaded));
        item.set("backend", spk::Json(entry->has_spec ? entry->spec.backend : std::string("onnx")));
        if (!entry->spec.precision.empty()) item.set("precision", spk::Json(entry->spec.precision));
        if (!entry->spec.pack_id.empty()) item.set("pack_id", spk::Json(entry->spec.pack_id));
        if (entry->session) {
            // A failed open can leave a wrapper whose default provider is CPU.
            item.set("provider", spk::Json(loaded ? entry->session->provider() : std::string("none")));
            item.set("model_path", spk::Json(entry->session->model_path()));
            item.set("status", spk::Json(entry->session->status()));
        } else {
            item.set("provider", spk::Json(std::string("none")));
            item.set("model_path", spk::Json(entry->spec.model_path));
            item.set("status", spk::Json(entry->last_status));
        }
        tasks.set(kv.first, std::move(item));
    }

    spk::Json out = spk::Json::object();
    out.set("ort_loaded", spk::Json(dll.loaded));
    if (!dll.version.empty()) out.set("ort_version", spk::Json(dll.version));
    out.set("ort_dll_path", spk::Json(dll.path));
    spk::Json avail = spk::Json::array();
    for (const auto& p : dll.available_providers) avail.push(spk::Json(p));
    out.set("available_providers", std::move(avail));
    out.set("idle_timeout_secs", spk::Json(double(default_idle_timeout().count())));
    out.set("ep_preference", spk::Json(effective_ep_preference()));
    out.set("device_id", spk::Json(double(effective_device_id())));
    out.set("intra_threads", spk::Json(double(effective_intra_threads())));
    out.set("tasks", std::move(tasks));
    out.set("smart_worker", smart_worker_.status_json());
    return out;
}

}  // namespace spkhost::ai
