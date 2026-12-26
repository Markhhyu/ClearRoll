// Only for a separate, single-source synthetic test process. No file paths in reports.
#include "trace.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <locale>
#include <mutex>
#include <sstream>
#include <string>
#include <vector>

namespace raw04 {
namespace {
namespace fs = std::filesystem;
static_assert(sizeof(float)==4 && std::numeric_limits<float>::is_iec559);
static_assert(std::endian::native==std::endian::little);

struct Step {
    unsigned cpu=0, tiles=0, dual=0, lens=0, opcodes=0, rcd=0, malvar=0;
    unsigned hue=0, look=0, interpolations=0, prepared=0, locations=0;
    std::string algorithm, where;
    bool changes=false, have_bayer=false, half=false, headroom=false;
    std::vector<std::string> kernels;
    std::vector<float> pre, post, uploaded, table, wb, matrix, expected, actual;
    int flip=-1;
    std::uint32_t cfa=0;
};
struct Batch {
    unsigned installs=0, starts=0;
    bool active=false;
    Step step;
    std::mutex guard;
};
Batch b;

void ensure(bool ok) {
    if (!ok) {
        std::fputs("raw04: rejected observer state\n",stderr);
        std::_Exit(97);
    }
}
Step& active() {
    ensure(b.active);
    return b.step;
}
fs::path root() {
    const char* base=std::getenv("CR_RAW04_TRACE");
    ensure(base && *base);
    const auto path=fs::u8path(base);
    ensure(path.is_absolute() && path.filename()=="T" && fs::is_directory(path)
           && fs::canonical(path)==path && !fs::is_symlink(path));
    return path;
}
void save(const std::string& name, const void* src, std::size_t bytes) {
    const auto dest=root()/name;
    ensure(!fs::exists(dest) && !fs::is_symlink(dest) && src && bytes>0);
    std::ofstream f(dest,std::ios::binary|std::ios::out);
    f.write(static_cast<const char*>(src),std::streamsize(bytes));
    f.close();
    ensure(bool(f));
}
void json(const std::string& name,const std::ostringstream& s) {
    const auto text=s.str();
    save(name,text.data(),text.size());
}
void bits(std::ostream& s,const std::vector<float>& v) {
    s<<"[";
    for(std::size_t i=0;i<v.size();++i){
        if(i) s<<",";
        s<<std::bit_cast<std::uint32_t>(v[i]);
    }
    s<<"]";
}
void array(std::ostream& s,const std::vector<float>& v) {
    s<<"[";
    for (std::size_t i=0;i<v.size();++i) {
        ensure(std::isfinite(v[i]));
        if (i) s<<",";
        s<<v[i];
    }
    s<<"]";
}
}  // namespace

void stage(const char* source_name) {
    std::lock_guard lock(b.guard);
    ensure(!b.active && source_name && std::strcmp(source_name,"source.dng")==0);
    ensure(b.starts==b.installs && b.starts<4);
    if (b.starts==0) ensure(fs::is_empty(root()));
    ++b.starts;
    b.step=Step{};
    b.active=true;
}

void hit(Hit h) {
    std::lock_guard lock(b.guard);
    auto& t=active();
    switch (h) {
    case Hit::Cpu: ++t.cpu; break;
    case Hit::Tile: ++t.tiles; break;
    case Hit::Dual: ++t.dual; break;
    case Hit::Lens: ++t.lens; break;
    case Hit::Opcodes: ++t.opcodes; break;
    case Hit::Rcd: ++t.rcd; break;
    case Hit::Malvar: ++t.malvar; break;
    case Hit::Hue: ++t.hue; break;
    case Hit::Look: ++t.look; break;
    case Hit::Staged: ++t.locations; t.where="staged"; break;
    case Hit::Lazy: ++t.locations; t.where="lazy"; break;
    }
}

void interpolation(const char* name) {
    std::lock_guard lock(b.guard);
    auto& t=active();
    ++t.interpolations;
    t.algorithm=name;
}
void dispatch(const char* name) {
    std::lock_guard lock(b.guard);
    active().kernels.emplace_back(name);
}
bool dispatched(bool status,const char* name) {
    if (status) dispatch(name);
    return status;
}
void prepared(bool changes) {
    std::lock_guard lock(b.guard);
    auto& t=active();
    t.changes=changes;
    ++t.prepared;
}
void bytes(const char* key,const float* p,std::size_t length) {
    std::lock_guard lock(b.guard);
    auto& t=active();
    std::string k=key;
    ensure(p && (k=="look"?length==12:length==128*96*3));
    std::vector<float>* v=k=="pre"?&t.pre:k=="post"?&t.post:k=="upload"?&t.uploaded:k=="look"?&t.table:nullptr;
    ensure(v && v->empty());
    v->assign(p,p+length);
}
void bayer(const float* wb,const float* mat,bool half,bool headroom) {
    std::lock_guard lock(b.guard);
    auto& t=active();
    ensure(!t.have_bayer && wb && mat);
    t.wb.assign(wb,wb+4);
    t.matrix.assign(mat,mat+9);
    t.half=half;
    t.headroom=headroom;
    t.have_bayer=true;
}

void parameters(const float* black,const float* scale,const float* white,float restore,int flip,const std::uint8_t* cfa) {
    std::lock_guard lock(b.guard);
    auto& t=active();
    ensure(t.have_bayer && t.expected.empty() && black && scale && white && cfa);
    t.expected.insert(t.expected.end(),black,black+4);
    t.expected.insert(t.expected.end(),scale,scale+4);
    t.expected.insert(t.expected.end(),t.matrix.begin(),t.matrix.end());
    t.expected.push_back(restore);
    t.expected.insert(t.expected.end(),white,white+4);
    t.flip=flip;
    t.cfa=0;
    for(int i=0;i<4;++i) t.cfa|=std::uint32_t(cfa[i])<<(8*i);
}
void upload(const float* data,std::size_t count,int flip,std::uint32_t cfa) {
    std::lock_guard lock(b.guard);
    auto& t=active();
    ensure(t.have_bayer && data && t.actual.empty() && (count==22 || count==18) && t.expected.size()>=count);
    ensure(t.flip==flip && t.cfa==cfa && std::memcmp(t.expected.data(),data,count*sizeof(float))==0);
    t.actual.assign(data,data+count);
}

void installed(unsigned long long revision,bool gpu_enabled,bool bayer_installed,
               int version,unsigned w,unsigned h,bool half,bool headroom,
               const char* profile,const float* cpu_wb,const float* cpu_matrix,unsigned warnings) {
    std::lock_guard lock(b.guard);
    auto& t=active();
    const auto i=b.installs;
    ensure(t.have_bayer==bayer_installed && t.locations==t.prepared && w==128 && h==96);
    const std::string file=fs::u8path(profile).filename().string();
    ensure(file.empty() || file=="active.dcp" || file=="identity.dcp" || file=="wrong.dcp");
    auto frame=[&](const char* suffix,const std::vector<float>& v){
        ensure(!v.empty() && std::all_of(v.begin(),v.end(),[](float x){ return std::isfinite(x); }));
        save(std::to_string(i)+"."+suffix+".f32",v.data(),v.size()*sizeof(float));
    };
    bool cpu_upload=false;
    if (t.have_bayer) {
        ensure(t.actual.size()==22 || t.actual.size()==18);
        ensure(half==t.half && headroom==t.headroom && t.pre.empty() && t.post.empty() && t.uploaded.empty());
    } else {
        ensure(cpu_wb && cpu_matrix);
        t.wb.assign(cpu_wb,cpu_wb+4);
        t.matrix.assign(cpu_matrix,cpu_matrix+12);
        frame("pre",t.pre);
        frame("post",t.post);
        cpu_upload=t.post.size()==t.uploaded.size() &&
            std::memcmp(t.post.data(),t.uploaded.data(),t.post.size()*sizeof(float))==0;
        ensure(cpu_upload);
    }
    if (!t.table.empty()) frame("look",t.table);
    std::ostringstream s;
    s.imbue(std::locale::classic());
    s<<std::boolalpha<<std::showpoint<<std::setprecision(std::numeric_limits<float>::max_digits10);
    s<<"{\"i\":"<<i<<",\"source_revision\":"<<revision<<",\"gpu_enabled\":"<<gpu_enabled
     <<",\"bayer\":"<<bayer_installed<<",\"rcd\":"<<t.rcd<<",\"malvar\":"<<t.malvar
     <<",\"cpu\":"<<t.cpu<<",\"algorithm\":\""<<t.algorithm<<"\",\"interpolations\":"<<t.interpolations
     <<",\"prepared\":"<<t.prepared<<",\"prepared_at\":\""<<t.where<<"\",\"changes\":"<<t.changes
     <<",\"hue_pixels\":"<<t.hue<<",\"look_pixels\":"<<t.look<<",\"dual\":"<<t.dual
     <<",\"lens\":"<<t.lens<<",\"opcodes\":"<<t.opcodes<<",\"wb\":";
    array(s,t.wb);
    s<<",\"matrix\":";
    array(s,t.matrix);
    s<<",\"cfa_packed\":"<<t.cfa<<",\"flip\":"<<t.flip<<",\"bayer_parameters\":";
    array(s,t.actual);
    s<<",\"wb_u32\":";
    bits(s,t.wb);
    s<<",\"matrix_u32\":";
    bits(s,t.matrix);
    s<<",\"params_u32\":";
    bits(s,t.actual);
    s<<",\"headroom\":"<<headroom<<",\"half\":"<<half<<",\"pv\":"<<version
     <<",\"w\":"<<w<<",\"h\":"<<h<<",\"profile\":\""<<file<<"\",\"cpu_upload\":"<<cpu_upload
     <<",\"warnings\":"<<warnings<<",\"ahd_tiles\":"<<t.tiles<<",\"kernels\":[";
    for (std::size_t j=0;j<t.kernels.size();++j) {
        if (j) s<<",";
        s<<"\""<<t.kernels[j]<<"\"";
    }
    s<<"]}\n";
    json(std::to_string(i)+".json",s);
    ++b.installs;
    b.active=false;
    b.step=Step{};
}

Checkpoint checkpoint(unsigned long long revision) {
    std::lock_guard lock(b.guard);
    ensure(!b.active);
    return {revision,b.installs,b.starts};
}
void missing(Checkpoint before,unsigned long long revision) {
    const auto after=checkpoint(revision);
    std::ostringstream s;
    s<<"{\"before\":"<<before.rev<<",\"after\":"<<after.rev
     <<",\"installed_before\":"<<before.installed<<",\"installed_after\":"<<after.installed
     <<",\"staged_before\":"<<before.staged<<",\"staged_after\":"<<after.staged<<"}\n";
    json("missing.json",s);
}
}  // namespace raw04
