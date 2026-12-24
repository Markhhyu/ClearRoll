"""Local, post-demosaic window control. Dedicated build only. No resampling."""

from instrument import once

WINDOW = r"""
        if (frame.bayer && session->source.buf) {
            auto& src = session->source;
            const auto path = std::getenv("RAW01C_WINDOW");
            const unsigned scale = frame.bayer->half_size ? 2u : 1u;
            const unsigned width = (src.w >= src.h ? 3072u : 2048u) / scale;
            const unsigned height = (src.w >= src.h ? 2048u : 3072u) / scale;
            if (src.w < width || src.h < height || src.c != 3) {
                engine->gpu->end_frame();
                g_error = "invalid research window";
                return nullptr;
            }
            const size_t x = (src.w-width)/2, y = (src.h-height)/2;
            if (!path || !*path || ((x | y | (src.w-width) | (src.h-height)) & 1u)) {
                engine->gpu->end_frame();
                g_error = "missing receipt or unaligned research window";
                return nullptr;
            }
            std::vector<float> original(src.elements()), tile(size_t(width)*height*3);
            if (!engine->gpu->read(src.buf.get(),0,original.data(),src.bytes(),upload_error)) {
                engine->gpu->end_frame();
                g_error = upload_error;
                return nullptr;
            }
            for (size_t i=0;i<height;++i)
                std::memcpy(tile.data()+i*width*3,original.data()+((i+y)*src.w+x)*3,width*3*sizeof(float));
            src.buf.reset();
            src.buf = engine->gpu->upload(tile.data(),tile.size()*sizeof(float),upload_error);
            if (src.buf) {
                auto f = std::fopen(path, "a");
                const int n = f ? std::fprintf(f, "%u %u %u %u %u %u %u\n",
                    scale, unsigned(src.w), unsigned(src.h), unsigned(x), unsigned(y), width, height) : -1;
                if (!f || std::fclose(f) || n <= 0) {
                    engine->gpu->end_frame();
                    g_error = "research window receipt failed";
                    return nullptr;
                }
            }
            src.w = width;
            src.h = height;
            // No WB rebalance, lens warp or halation in this dedicated control.
            session->clipped_pixels.clear();
            session->bayer.valid = false;
        }
"""


def windowed(engine, handlers):
    anchor = "        engine->gpu->end_frame();\n        if (!session->source.buf)"
    engine = once(engine, anchor, WINDOW + anchor)
    for axis in ("width", "height"):
        source = "session->source." + axis[0]
        field = "frame." + axis
        engine = once(engine, f'meta.set("{axis}", Json(double({field})));',
                      f'meta.set("{axis}", Json(double({source})));')
    engine = once(engine, "double(frame.width) * double(frame.height) / 1e4",
                  "double(session->source.w) * double(session->source.h) / 1e4")
    anchor = "    if (staged.bayer) {\n        const auto& bayer_raw = *staged.bayer;"
    handlers = once(handlers, anchor, """
    if (!staged.bayer || (staged.gpu_lens && staged.gpu_lens->info.applied))
        throw HostError{"engine_error", "research window requires unwarped GPU Bayer"};
""" + anchor)
    anchor = "        opened = take_json(reply);"
    handlers = once(handlers, anchor, anchor + """
        const auto& meta = opened.at("meta");
        const double w = meta.at("width").as_double(), h = meta.at("height").as_double();
        const int scale = input.half_size ? 2 : 1;
        if (std::max(w,h)*scale != 3072 || std::min(w,h)*scale != 2048) {
            spk_session_release(handle);
            throw HostError{"engine_error", "unexpected research window"};
        }
        staged.decoded.frame.width = int(w);
        staged.decoded.frame.height = int(h);
""")
    return engine, handlers
