    // Inserted only into the isolated API-24 research child.
    OrtAllocator* allocator{};
    ok(api->GetAllocatorWithDefaultOptions(&allocator));
    OrtMemoryInfo* memory{};
    ok(api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &memory));
    OrtSession* session{};
    OrtSessionOptions* opts{};
    constexpr size_t edge = 1024, count = edge*edge;
    const int64_t dimensions[] = {1, 3, edge, edge};
    fs::path directory;
    for (int step = 0; step < 3; ++step) {
        command('G');
        const bool reuse = role == 'S' && step == 1;
        const bool retain = role == 'S' && step == 0;
        require((session != nullptr) == reuse && (env != nullptr) == reuse && (opts != nullptr) == reuse);
        ClockRow row;
        row.mark(0);
        if (!reuse) {
            directory = std::to_string(step);
            require(fs::is_empty(directory));
            auto prefix = directory / "ort";
            init();
            opts = options();
            ok(append(opts, 0));
            const char key[] = "session.disable_cpu_ep_fallback";
            ok(api->AddSessionConfigEntry(opts, key, "1"));
            char value[8]{};
            size_t n = sizeof(value);
            ok(api->GetSessionConfigEntry(opts, key, value, &n));
            require(value[0] == '1' && value[1] == 0);
            ok(api->EnableProfiling(opts, prefix.c_str()));
            row.mark(1);
            ok(api->CreateSession(env, model.c_str(), opts, &session));
            require(session);
            row.mark(2);
        } else {
            row.skip(1);
            row.skip(2);
        }
        char* input{};
        char* output{};
        ok(api->SessionGetInputName(session, 0, allocator, &input));
        ok(api->SessionGetOutputName(session, 0, allocator, &output));
        const char* inputs[] = {input};
        const char* outputs[] = {output};
        {
            std::vector<float> data(count*3);
            for (int y = 0; y < 1024; ++y) {
                for (int x = 0; x < 1024; ++x) {
                    int dx = x-512-(step-1)*112, dy = y-512;
                    bool inside = 9*dx*dx + 4*dy*dy < 9*256*256;
                    const size_t j = y*edge+x;
                    data[j] = inside ? .41f : -.38f;
                    data[j+count] = inside ? .17f : 0.f;
                    data[j+2*count] = inside ? -.19f : .28f;
                }
            }
            OrtValue* in{};
            OrtValue* out{};
            ok(api->CreateTensorWithDataAsOrtValue(memory, data.data(), data.size()*sizeof(float),
                dimensions, 4, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in));
            const OrtValue* batch[] = {in};
            row.mark(3);
            ok(api->Run(session, nullptr, inputs, batch, 1, outputs, 1, &out));
            row.mark(4);
            require(out);
            api->ReleaseValue(in);
            OrtTensorTypeAndShapeInfo* info{};
            ok(api->GetTensorTypeAndShape(out, &info));
            ONNXTensorElementDataType element;
            ok(api->GetTensorElementType(info, &element));
            size_t rank{};
            ok(api->GetDimensionsCount(info, &rank));
            require(rank == 4 && element == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT);
            int64_t dims[4]{};
            ok(api->GetDimensions(info, dims, 4));
            require(dims[0]==1 && dims[1]==1 && dims[2]==edge && dims[3]==edge);
            api->ReleaseTensorTypeAndShapeInfo(info);
            void* plane{};
            ok(api->GetTensorMutableData(out, &plane));
            require(plane);
            std::ofstream file(std::to_string(step)+".bin", std::ios::binary);
            file.write(static_cast<const char*>(plane), count*sizeof(float));
            file.close();
            require(file.good());
            api->ReleaseValue(out);
            ok(api->AllocatorFree(allocator, input));
            ok(api->AllocatorFree(allocator, output));
        }
        row.mark(5);
        std::puts("RELEASE");
        std::fflush(stdout);
        command('R');
        row.mark(6);
        if (!retain) {
            char* path{};
            ok(api->SessionEndProfiling(session, allocator, &path));
            require(path && fs::path(path).parent_path() == directory);
            ok(api->AllocatorFree(allocator, path));
            api->ReleaseSession(session);
            api->ReleaseSessionOptions(opts);
            session = nullptr;
            opts = nullptr;
            release();
            row.mark(7);
        } else row.skip(7);
        row.emit(static_cast<char>(role), 8);
    }
    require(!env && !session && !opts);
    api->ReleaseMemoryInfo(memory);
