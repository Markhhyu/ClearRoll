// S1-G, compiled only inside the B1 test harness after its original capture function.
// Forward every call to the original backend. Hold copies of host values,
// never a BufferRef for observation. No inference from a device name.
using gpu::Buffer;
using gpu::BufferRef;
using gpu::PoolStats;

struct Observer final : Gpu {
    Gpu& out;
    explicit Observer(Gpu& out) : out(out) {}
// FWD
    struct Upload {
        uint32_t seq;
        std::vector<double> values;
    };
    uint32_t seq = 0, seen = 0;
    std::map<Buffer*, Upload> matrix, table;
    std::map<Buffer*, std::vector<float>> scenes;
    Buffer* first_matrix = nullptr;
    Buffer* first_table = nullptr;
    Buffer* first_scene = nullptr;
    // Logical identity only. No raw addresses leave the process.
    uint32_t ledger[3][14]{};

    BufferRef upload(const void* data, size_t bytes, std::string& err) override {
        auto b = out.upload(data, bytes, err);
        if (b && data && bytes == w * h * 3 * sizeof(float)) {
            auto& dst = scenes[b.get()];
            dst.resize(w * h * 3);
            std::memcpy(dst.data(), data, bytes);
        }
        return b;
    }
    BufferRef upload_persistent_f32(const double* data, size_t n, std::string& err) override {
        auto b = out.upload_persistent_f32(data, n, err);
        if (b && n == 9) matrix[b.get()] = {++seq, std::vector<double>(data, data + n)};
        return b;
    }
    BufferRef upload_lut_2d(const double* data, size_t n, uint32_t side, std::string& err) override {
        auto b = out.upload_lut_2d(data, n, side, err);
        if (b && side == 192 && n == 192*192*3)
            table[b.get()] = {++seq, std::vector<double>(data, data + n)};
        return b;
    }
    bool dispatch(const char* kernel, const std::vector<Arg>& args, size_t threads, std::string& err) override {
        const std::string name(kernel);
        require(name != "spk_tc_b" && name != "spk_lut2d_cubic" && name != "spk_lut2d_cubic_image",
                "unfused reconstruction");
        if (name != "spk_upsample_expose" && name != "spk_upsample_expose_image")
            return out.dispatch(kernel, args, threads, err);
        require(period == seen && seen < 3 && args.size() == 6 && threads == w*h, "dispatch geometry");
        for (unsigned i : {0,1,2,5}) {
            require(args[i].buffer && !args[i].bytes && !args[i].size, "buffer argument");
            for (unsigned j : {0,1,2,5})
                require(i == j || args[i].buffer != args[j].buffer, "argument alias");
        }
        const auto in = args[0].buffer, m = args[1].buffer, lut = args[2].buffer;
        require(scenes.count(in) && matrix.count(m) && table.count(lut), "unbound uploads");
        require(args[3].bytes && !args[3].buffer && args[3].size == 4 &&
                args[4].bytes && !args[4].buffer && args[4].size == 8, "inline constants");
        if (seen == 0) {
            first_scene = in;
            first_matrix = m;
            first_table = lut;
        } else if (seen == 1) {
            require(first_scene == in && first_matrix == m && first_table == lut, "replay bindings");
        } else {
            // Only the two persistent original uploads are still live.
            require(first_matrix != m && first_table != lut && first_matrix != lut && first_table != m,
                    "reused original uploads");
        }
        const auto& u = matrix.at(m);
        const auto& v = table.at(lut);
        uint32_t* row = ledger[seen];
        row[0] = period;
        row[1] = out.is_sampled_lut(lut);
        row[2] = (name == "spk_upsample_expose_image");
        row[3] = uint32_t(threads);
        row[4] = u.seq;
        row[5] = v.seq;
        std::memcpy(row + 6, args[3].bytes, 4);
        std::memcpy(row + 7, args[4].bytes, 8);
        require(row[1] == row[2] && row[7] == 192 && row[8] == threads, "dispatch signature");
        const std::string stem = "obs_" + std::to_string(seen) + "_";
        save(stem + "matrix.f64", u.values.data(), u.values.size() * sizeof(double));
        save(stem + "table.f64", v.values.data(), v.values.size() * sizeof(double));
        save(stem + "scene.f32", scenes.at(in).data(), scenes.at(in).size() * sizeof(float));
        for (uint32_t n : {0u,1u,2u,5u})
            require(out.size_bytes(args[n].buffer) <= UINT32_MAX, "capacity overflow");
        row[10] = uint32_t(out.size_bytes(m));
        row[11] = uint32_t(out.size_bytes(lut));
        row[12] = uint32_t(out.size_bytes(in));
        row[13] = uint32_t(out.size_bytes(args[5].buffer));
        row[9] = out.dispatch(kernel, args, threads, err);
        ++seen;
        return row[9] == 1;
    }
};

template<typename T>
std::vector<T> load_exact(const char* name, size_t count) {
    std::vector<T> data(count);
    std::ifstream f(name, std::ios::binary);
    f.read(reinterpret_cast<char*>(data.data()), std::streamsize(sizeof(T) * count));
    require(bool(f) && f.peek() == EOF, "invalid injection input");
    return data;
}

void store_frame(Gpu& gpu, const Image& im, const std::string& name) {
    const auto data = readback(gpu, im);
    save("i_" + name + ".f32", data.data(), im.bytes());
}

Image advance(Gpu& gpu, Pipeline& pipe, Image im, const Pipeline::Stage* stages, size_t start, size_t count) {
    Pipeline::Chain chain;
    chain.cur = std::move(im);
    for (size_t i = start; i < count; ++i) {
        Pipeline::Chain next;
        const auto run_stage = stages[i].run;
        require((pipe.*run_stage)(std::move(chain), next, error), error);
        store_frame(gpu, next.cur, stages[i].name);
        const bool log = std::string(stages[i].name) == "film_log_and_curves";
        require(bool(next.log_e_film.buf) == log, "injected log lifetime");
        if (log) store_frame(gpu, next.log_e_film, "log_e");
        chain = std::move(next);
    }
    return std::move(chain.cur);
}

void inject(Observer& gpu, Pipeline& pipe) {
    static_assert(sizeof(float) == 4 && sizeof(double) == 8);
    require(gpu.seen == 2 && Pipeline::kFilmStageCount == 7 && Pipeline::kPrintStageCount == 5 &&
            std::string(Pipeline::kFilmStages[0].name) == "film_scale_and_expose", "old stages");
    const auto source = load_exact<float>("scene.f32", w*h*3);
    const auto matrix = load_exact<double>("in_matrix.f64", 9);
    const auto table = load_exact<double>("in_table.f64", 192*192*3);
    const float gain = load_exact<float>("in_gain.f32", 1)[0];
    require(gain == 1 || gain == 2, "gain");
    const auto scene = gpu.upload(source.data(), source.size() * sizeof(float), error);
    const auto lut = gpu.upload_lut_2d(table.data(), table.size(), 192, error);
    const auto m = gpu.upload_persistent_f32(matrix.data(), matrix.size(), error);
    require(scene && m && lut, error);
    Image exposure;
    exposure.w = w;
    exposure.h = h;
    exposure.c = 3;
    exposure.buf = gpu.alloc(exposure.bytes(), error);
    const uint32_t meta[2] = {192, w*h};
    const char* kernel = gpu.is_sampled_lut(lut.get()) ? "spk_upsample_expose_image" : "spk_upsample_expose";
    require(exposure.buf && gpu.dispatch(kernel,
            {Arg::buf(scene), Arg::buf(m), Arg::buf(lut), Arg::inline_bytes(&gain,1),
             Arg::inline_bytes(meta,2), Arg::buf(exposure.buf)}, w*h, error), error);
    const auto values = readback(gpu, exposure);
    save("i_film_scale_and_expose.f32", values.data(), exposure.bytes());
    Image input = exposure;
    input.buf = gpu.upload(values.data(), exposure.bytes(), error);
    require(input.buf && input.buf.get() != exposure.buf.get(), "reupload");
    store_frame(gpu, input, "reupload");
    auto negative = advance(gpu, pipe, std::move(input), Pipeline::kFilmStages, 1, Pipeline::kFilmStageCount);
    auto rgb = advance(gpu, pipe, std::move(negative), Pipeline::kPrintStages, 0, Pipeline::kPrintStageCount);
    const uint32_t pack_meta[3] = {w*h, w, w};
    std::vector<uint16_t> rgba(w*h*4);
    const size_t bytes = rgba.size() * sizeof(uint16_t);
    auto packed = gpu.alloc(bytes, error);
    require(packed && gpu.dispatch("spk_to_rgba16",
            {Arg::buf(rgb.buf), Arg::inline_bytes(pack_meta,3), Arg::buf(packed)}, w*h,error) &&
            gpu.flush(error) && gpu.read(packed.get(),0,rgba.data(),bytes,error),error);
    require(gpu.seen == 3 && !gpu.device_lost(), "device state");
    save("i_packed.u16",rgba.data(),bytes);
    save("calls.u32",gpu.ledger,sizeof(gpu.ledger));
}
