// Inside Components::run. Stand in for curve lookup and raw correction with
// the same frame allocations. Keep log_raw live for both applications.
Blur blur_(gpu_);
struct { int coupler_matrix_same, coupler_matrix_inter; } baked_{};
auto allocate = [&](Image& dst) {
    dst.w = d_in.w;
    dst.h = d_in.h;
    dst.buf = gpu_->alloc(d_in.bytes(), error);
    return dst.valid();
};
Image log_raw;
if (!allocate(log_raw)) return false;
auto eval_raw = [&](const Image&, int, Image& dst) { return allocate(dst); };
auto apply_corr = [&](const Image&, Image& dst) {
    Image corrected;
    return allocate(corrected) && allocate(dst);
};
unsigned seen = 0;
const bool same_fir = 16 * std::max(d_in.w, d_in.h) < 105000;
const size_t same = same_fir ? 8u : 7u;
// One height after each full-plane allocation. Both inputs are included.
// Each interlayer mixture adds one zero frame and four successive outputs.
auto verify_peaks = [&]() {
    std::vector<size_t> path = {
        1, 2, 3, 4, 5, 6, 7, // inputs, raw pair, total, corrected log, flat
    };
    for (unsigned round = 0; round < 2; ++round) {
        path.insert(path.end(), {6, 7});
        if (same == 8) path.push_back(8);
        path.insert(path.end(), {6, 7, 7, 7, 7, 6, 5, 6});
        if (!round) path.insert(path.end(), {5, 5, 5, 6});
    }
    path.push_back(5);
    return path == gpu_->heights;
};
auto observe = [&](const Image& input, const std::vector<Blur::Component>& components,
                   Image& output, std::string& message) {
    const auto first = gpu_->calls.size();
    const bool inter = seen % 2;
    const bool fir = !inter && same_fir;
    if (gpu_->live != 5 || components.size() != (inter ? 4u : 1u)) return false;
    for (const auto& component : components)
        for (double sigma : component.sigma)
            if ((sigma < 3.0) != fir) return false;
    gpu_->local = 0;
    if (!blur_.mixture(input, components, output, message)) return false;
    ++seen;
    if (gpu_->calls.size() != first + 2 * components.size()
        || gpu_->live != 6 || gpu_->local != (fir ? 8u : 7u)) return false;
    for (size_t i = first; i < gpu_->calls.size(); i += 2) {
        if (gpu_->calls[i] != (fir ? "spk_sep_fir_v_tiled" : "spk_iir_h_tiled")
            || gpu_->calls[i + 1] != (fir ? "spk_sep_fir_h_tiled" : "spk_iir_df_acc")
            || gpu_->inplace[i] || gpu_->inplace[i + 1] == fir) return false;
    }
    return true;
};
