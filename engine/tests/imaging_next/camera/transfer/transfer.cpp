// CPU model of the four boundaries. Real host data types and core functions,
// simulated handle ownership and queue. No file decode, device or actual session.
#include "host/session_handlers.hpp"
#include "host/rpc_common.hpp"
#include "camera_ssf.hpp"
#include "hanatos.hpp"
#include "params.hpp"
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
using namespace spk;
using spkhost::app::StagedDecode;
using spkhost::app::str;
using std::string;

struct Item {
    spkhost::Request q;
    StagedDecode staged;
};
#include "original.inc"

void check(bool ok, const string& why) {
    if (!ok) throw std::runtime_error(why);
}
Json parse(const string& text) {
    Json j;
    string e;
    check(Json::parse(text,j,e),e);
    return j;
}
string field(const Json& obj, const string& key) {
    check(obj.at(key).is_string(), key);
    return obj.at(key).as_string();
}

struct Core {
    Blob blob;
    Colour colour;
    Json db;
    Params stock;
    explicit Core(const string& dir) {
        std::ifstream file(dir+"/neutral_print_filters.json",std::ios::binary);
        string s{std::istreambuf_iterator<char>(file),{}}, e;
        db = parse(s);
        check(blob.open(dir+"/spektrafilm_constants.bin",e) && colour.init(blob,e) &&
              init_params(dir,"kodak_vision3_50d","kodak_2393",db,stock,e), e);
    }
};

struct Binding {
    string photo,revision,make,model;
    bool split = false, half = false;
    int handle = 0;
    Params p;
};

Json matrix(const Mat3& m) {
    Json j = Json::array();
    for (const auto& row : m.m) for (double x : row) j.push(Json(x));
    return j;
}

Json inspect(Core& core, const Binding& s, bool short_table) {
    const Params& p = s.p;
    const auto& mode = p.camera.ssf_profile;
    const string id = (s.split && mode == "auto") ? strict(s.make,s.model) : original_id(p);
    Json out = Json::object();
    out.set("id",str(id));
    out.set("mode",str(mode));
    out.set("photo",str(s.photo));
    out.set("revision",str(s.revision));
    out.set("handle",Json(double(s.handle)));
    out.set("half",Json(s.half));
    out.set("policy",str(s.split ? "pair-v1" : "legacy"));
    out.set("make",str(s.make));
    out.set("model",str(s.model));
    out.set("hint",str(p.camera.camera_model_hint));
    out.set("readback",read_params(p));
    Mat3 b, a = Mat3::identity();
    Vec sensitivity;
    string e;
    const auto& space = p.io.input_color_space;
    const auto& light = p.film.info.reference_illuminant;
    check(space == "ProPhoto RGB" && light == "D55" && !p.film.info.is_bw() &&
          p.film.info.stock == "kodak_vision3_50d" && p.print.info.stock == "kodak_2393" &&
          tc_b_matrix(core.colour,core.blob,space,light,b,e) &&
          film_sensitivity(core.colour,core.blob,p.film,p.camera,sensitivity,e) &&
          sensitivity.size() == 243,"material "+e);
    if (short_table) sensitivity.pop_back();
    out.set("length",Json(double(sensitivity.size())));
    Mat3 m = b;
    int calls = 0, multiplies = 0;
    string status = mode == "off" ? "off" : "unmatched";
    if (!id.empty()) {
        ++calls;
        check(compute_camera_ssf_adaptation(core.colour,core.blob,id,space,light,sensitivity,a,e),e);
        m = b*a;
        ++multiplies;
        const bool identity = matrix(a).dump() == matrix(Mat3::identity()).dump();
        status = identity ? (short_table ? "short-identity" : "identity") : "applied";
    }
    out.set("status",str(status));
    out.set("calls",Json(double(calls)));
    out.set("multiplies",Json(double(multiplies)));
    out.set("adapt",matrix(a));
    out.set("combined",matrix(m));
    Json samples = Json::array();
    const double x[][3] = {{.18,.18,.18},{1,0,0},{0,1,0},{0,0,1},{.52,.23,.09}};
    for (const auto& v : x) {
        double z[3];
        m.apply(v,z);
        for (double k : z) samples.push(Json(k));
    }
    out.set("samples",samples);
    return out;
}

// An explicit envelope opts in; it never becomes a recipe field. Replacements
// are prepared completely before committing the new binding.
struct Model {
    Core& core;
    std::optional<Binding> current;
    std::map<string,Item> queue;
    int next = 1;

    static Item item(const Json& wire) {
        Item result;
        result.q.params = parse(wire.at("request").dump());
        result.q.method = field(wire,"op");
        auto& m = result.staged.decoded.probe.metadata;
        const auto& d = wire.at("decoded");
        m.make = field(d,"make");
        m.model = field(d,"model");
        result.staged.file_revision = field(d,"revision");
        result.staged.bayer.emplace().half_size = d.at("half").as_bool();
        return result;
    }

    Json step(const Json& wire) {
        const string op = field(wire,"op");
        Json r = Json::object();
        auto finish = [&](const string& status) {
            r.set("state",str(status));
            r.set("foreground",Json(double(current ? current->handle : 0)));
            return r;
        };
        if (op == "upgrade") {
            // No new decode, no new binding. Require the same source and revision.
            if (!current || current->photo != field(wire,"photo") ||
                current->revision != field(wire,"revision")) return finish("wrong-source");
            if (!current->half) return finish("already-full");
            current->half = false;
            r.set("observed",inspect(core,*current,false));
            return finish("same-handle");
        }
        if (op == "queue") {
            auto [it,ok] = queue.emplace(field(wire,"job"),item(wire));
            check(ok,"duplicate job");
            r.set("queued",it->second.q.params);
            return finish("queued");
        }
        const bool exporting = op == "export";
        check(exporting || op == "open" || op == "renew","operation");
        Item it = exporting ? std::move(queue.at(field(wire,"job"))) : item(wire);
        if (exporting) queue.erase(field(wire,"job"));
        const auto& request = it.q.params;
        const auto& staged = it.staged;
        r.set("request",request);
        const auto& md = staged.decoded.probe.metadata;
        Binding s;
        s.photo = field(request,"photo");
        s.revision = staged.file_revision;
        s.half = staged.bayer->half_size;
        if (s.revision.empty() || s.revision != field(request,"revision") ||
            s.revision != field(request,"photo")+":"+field(request,"version"))
            return finish("wrong-source");
        if (op == "renew") {
            if (!current || current->photo != s.photo) return finish("wrong-source");
            s.split = current->split;
            if (request.has("policy") || request.has("params")) return finish("override");
        } else if (request.has("policy")) {
            if (field(request,"policy") != "pair-v1") return finish("invalid-policy");
            s.split = true;
        }
        // Get the actual parameter serialization. It does not contain a session hint.
        Json delta;
        if (op == "renew") delta = parse(read_params(current->p).dump());
        else if (exporting) delta = parse(original_export(it));
        else delta = request.at("params");
        check(delta.is_object(),"params");
        if (op == "open" && !s.split) delta = parse(original_open(staged,delta.dump()));
        r.set("delta",delta);
        Json plain = Json::object();
        for (const auto& kv : delta.fields()) {
            if (kv.first == "camera_model_hint") {
                if (!kv.second.is_string()) return finish("invalid-hint");
                if (!s.split) s.p.camera.camera_model_hint = kv.second.as_string();
            } else plain.set(kv.first,kv.second);
        }
        string e,key;
        if (!validate_delta(plain,e,key)) {
            r.set("invalid",str(key));
            return finish("invalid-params");
        }
        const auto hint = s.p.camera.camera_model_hint;
        s.p = core.stock;
        s.p.camera.camera_model_hint = hint;
        if (s.split) {
            s.make = md.make;
            s.model = md.model;
        }
        s.p.io.output_color_space = "ProPhoto RGB";
        s.p.io.output_cctf_encoding = true;
        apply_delta(s.p,plain);
        check(digest(s.p,core.db,e),e);
        s.handle = next++;
        r.set("observed",inspect(core,s,request.at("short").as_bool()));
        if (!exporting) current = std::move(s);
        return finish(exporting ? "exported" : "installed");
    }
};
} // namespace

int main(int argc,char** argv) try {
    check(argc == 2,"r49t resources");
    Core core(argv[1]);
    Model model{core};
    string line;
    while (std::getline(std::cin,line)) {
        Json response = model.step(parse(line));
        std::cout << response.dump() << '\n';
    }
    check(model.queue.empty() && std::cin.eof() && std::cout.good(),"drain");
} catch (const std::exception& e) {
    std::cerr << "R49T " << e.what() << '\n';
    return 1;
}
