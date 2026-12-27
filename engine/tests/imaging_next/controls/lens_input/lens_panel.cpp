// Reproduce the 20 fixed catalog rows without opening any photo.
#include "lens_correction.hpp"
#include "lens_db.hpp"
#include <iostream>
#include <stdexcept>

namespace {
constexpr const char* body = "ILCE-7M4";
constexpr const char* gm = "FE 35mm f/1.4 GM (SEL35F14GM)";
struct Query {
    const char* model;
    const char* lens;
    double mm=35, stop=1.4;
};

constexpr Query controls[] = {
    {body,gm}, {body,"FE 35mm F1.4 GM"}, {body,"FE 35mm f/1.4 GM"}, {body,"SEL35F14GM"},
    {body,"Sony FE 35mm F1.4 GM"}, {body,"FE 35mm f/1.4 ZA"}, {body,"FE 35mm F1.4"},
    {body,"FE 35mm"}, {body,"Uncatalogued"}, {"Alpha 7 IV",gm}, {"Sony Alpha 7 IV",gm},
    {"A7 IV",gm}, {"A7M4",gm}, {"Unknown body",gm}, {"Nikon D850",gm},
    {"Canon EOS 5D Mark IV",gm}, {body,gm,0}, {body,"Tamron 28-75mm F2.8 Di III VXD G2 (A063)",34,2.8},
    {body,gm,34}, {body,gm,105}
};
}

int main(int argc,char** argv) try {
    using namespace spkhost;
    if (argc != 2) return 2;
    const auto path=std::filesystem::path(argv[1]) / "lensfun" / "version_2";
    lens_database(path);
    lensdb::Database db;
    if (!db.load_directory(path)) return 3;
    int n=0;
    for (const auto& q:controls) {
        Probe p;
        p.kind=FileKind::Raw;
        p.width=384; p.height=256;
        p.metadata.model=q.model;
        p.metadata.lens=q.lens;
        if (q.mm>0) p.metadata.focal_mm=q.mm;
        p.metadata.aperture=q.stop;
        const auto info=inspect_lens(p);
        const auto cameras=db.find_cameras(nullptr,q.model);
        const auto lenses=cameras.size()==1 ? db.find_lenses(cameras.front(),nullptr,q.lens)
                                           : std::vector<lensdb::LensMatch>{};
        int ties=0;
        for (const auto& entry:lenses) ties+=int(entry.score==lenses.front().score);
        const bool selected=cameras.size()==1 && ties==1 && q.mm>0;
        const int mask=int(info.distortion)+2*int(info.tca)+4*int(info.vignetting);
        if (info.applied || info.available!=(mask!=0) ||
            (selected ? info.profile!=lenses.front().lens->model.get() : !info.profile.empty())) return 4;
        std::cout<<++n<<'\t'<<cameras.size()<<'\t'<<lenses.size()<<'\t'<<ties<<'\t'<<selected
                 <<'\t'<<(selected && info.profile==q.lens)<<'\t'<<(info.profile==gm)<<'\t'
                 <<(info.profile.find("A063")!=std::string::npos)<<'\t'<<mask<<'\t'<<info.applied
                 <<'\t'<<(selected && info.focus_distance_assumed)<<'\t'<<(q.mm==0)<<'\t'<<info.profile<<'\n';
    }
    return n==20 ? 0:5;
} catch (...) {
    return 1;
}
