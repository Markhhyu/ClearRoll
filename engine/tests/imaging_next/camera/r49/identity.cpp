// CPU-only contract probes. No session, GPU, image, or write to an edit recipe.
#include "camera_ssf.hpp"
#include "hanatos.hpp"
#include "json.hpp"
#include "params.hpp"
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
using namespace spk;

void need(bool ok, const std::string& reason) {
    if (!ok) throw std::runtime_error(reason);
}

std::string lower(std::string s) {
    for (auto& c : s) if (c >= 'A' && c <= 'Z') c += 'a'-'A';
    return s;
}

// A closed, experimental vocabulary for this corpus, not a general EXIF policy.
std::string strict(const std::string& make, const std::string& model) {
    if (lower(make) != "sony") return {};
    const auto md = lower(model);
    if (md == "ilce-7m4" || md == "a7 iv" || md == "a7m4" || md == "sony alpha 7 iv")
        return "sony_a7m4";
    if (md == "ilce-7rm2") return "sony_a7r2";
    return {};
}

Json identify(const Json& fields) {
    need(fields.at("make").is_string() && fields.at("model").is_string(), "fields");
    const auto& make = fields.at("make").as_string();
    const auto& model = fields.at("model").as_string();
    const std::string hint = make.empty() && model.empty() ? "" : make + " " + model;
    const size_t cut = hint.find(' ');
    Json r = fields;
    r.set("hint", Json(hint));
    r.set("legacy", Json(match_camera_ssf_from_exif("", hint)));
    r.set("flat", Json(cut == std::string::npos ? std::string{} :
                       strict(hint.substr(0,cut), hint.substr(cut+1))));
    r.set("pair", Json(strict(make,model)));
    return r;
}

Json matrix(const Mat3& x) {
    Json m = Json::array();
    for (auto& row : x.m) for (double v : row) m.push(Json(v));
    return m;
}

Json response(const Mat3& b, const Mat3& a) {
    Json r = Json::object(), samples = Json::array();
    Mat3 m = b*a;
    r.set("adapt", matrix(a));
    r.set("combined", matrix(m));
    const double colours[][3] = {{.18,.18,.18},{1,0,0},{0,1,0},{0,0,1},{.52,.23,.09}};
    for (const auto& x : colours) {
        double z[3];
        m.apply(x,z);
        for (double v : z) samples.push(Json(v));
    }
    r.set("samples",samples);
    return r;
}

Json calculate(const std::string& dir) {
    std::string err;
    Blob blob;
    Colour colour;
    Params p;
    Json db, out = Json::object(), values = Json::array();
    std::ifstream file(dir+"/neutral_print_filters.json",std::ios::binary);
    std::string text{std::istreambuf_iterator<char>(file), {}};
    need(blob.open(dir+"/spektrafilm_constants.bin",err) && colour.init(blob,err) &&
         Json::parse(text,db,err) && init_params(dir,"kodak_vision3_50d","kodak_2393",db,p,err) &&
         digest(p,db,err),err);
    const auto& space = p.io.input_color_space;
    const auto& light = p.film.info.reference_illuminant;
    Vec s;
    Mat3 b;
    need(!p.film.info.is_bw() && film_sensitivity(colour,blob,p.film,p.camera,s,err) &&
         s.size() == 243 && tc_b_matrix(colour,blob,space,light,b,err), "setup "+err);
    for (double x : s) values.push(Json(x));
    out.set("film", Json(p.film.info.stock));
    out.set("light", Json(light));
    out.set("space", Json(space));
    out.set("sensitivity",values);
    out.set("base",matrix(b));
    out.set("off",response(b,Mat3::identity()));
    // As in the pipeline, the correction is on the right. Also expose the
    // successful identity fallback when just one sensitivity sample is missing.
    for (std::string id : {"sony_a7m4","sony_a7r2"}) {
        for (bool cut : {false,true}) {
            Mat3 a;
            std::string error;
            Vec input(s.begin(), s.end()-int(cut));
            need(compute_camera_ssf_adaptation(colour,blob,id,space,light,input,a,error) &&
                 error.empty(),"adaptation "+id);
            out.set(id+(cut ? "_short" : ""),response(b,a));
        }
    }
    Mat3 invalid;
    std::string fail;
    s.pop_back();
    need(!compute_camera_ssf_adaptation(colour,blob,"unknown",space,light,s,invalid,fail) &&
         !fail.empty(),"unknown must fail");
    out.set("unknown",Json(fail));
    return out;
}
}  // namespace

int main(int argc, char** argv) try {
    need(argc == 2, "r49 resources");
    std::string text{std::istreambuf_iterator<char>(std::cin), {}}, err;
    Json src, rows = Json::array(), result = Json::object();
    need(Json::parse(text,src,err) && src.is_array() && !src.items().empty(),"synthetic table");
    for (const auto& fields : src.items()) rows.push(identify(fields));
    result.set("rows",rows);
    result.set("response",calculate(argv[1]));
    std::cout << result.dump() << '\n';
    return std::cout.good() ? 0 : 1;
} catch (const std::exception& e) {
    std::cerr << "R49: " << e.what() << '\n';
    return 1;
}
