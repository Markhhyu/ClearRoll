#include "lens_correction.hpp"
#include "lens_db.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>
using namespace spkhost;
void require(bool b,const char* text){if(!b)throw std::runtime_error(text);}
void require_near(double a,double b,double tol,const char* why){
    if(!std::isfinite(a)||std::abs(a-b)>tol)throw std::runtime_error(std::string(why)+": "+std::to_string(a)+" vs "+std::to_string(b));
}
FloatImage oriented(const FloatImage& src,int o) {
    FloatImage dst=src;dst.width=o>=5?src.height:src.width;dst.height=o>=5?src.width:src.height;
    for(uint32_t y=0;y<src.height;++y)for(uint32_t x=0;x<src.width;++x) {
        uint32_t u=x,v=y;
        switch(o){case 2:u=src.width-1-x;break;case 3:u=src.width-1-x;v=src.height-1-y;break;
        case 4:v=src.height-1-y;break;case 5:u=y;v=x;break;case 6:u=src.height-1-y;v=x;break;
        case 7:u=src.height-1-y;v=src.width-1-x;break;case 8:u=y;v=src.width-1-x;break;}
        for(int c=0;c<3;++c)dst.rgb[(size_t(v)*dst.width+u)*3+c]=src.rgb[(size_t(y)*src.width+x)*3+c];
    }return dst;
}
int main(int argc,char**argv) {
    try {
        require(argc==2,"owned fixture directory required");
        const auto dir=std::filesystem::path(argv[1]);std::filesystem::create_directories(dir);
        std::ofstream(dir/"test.xml")<<R"(<lensdatabase version="2">
        <mount><name>Fixture mount</name></mount>
        <camera><maker>Test</maker><model>Fixture Camera</model><mount>Fixture mount</mount><cropfactor>1</cropfactor></camera>
        <lens><maker>Test</maker><model>Fixture Lens 50mm f/4</model><mount>Fixture mount</mount><cropfactor>1</cropfactor>
        <calibration><distortion model="poly3" focal="50" k1="-0.15"/>
        <tca model="linear" focal="50" kr="1.015" kb="0.985"/>
        <vignetting model="pa" focal="50" aperture="4" distance="1000" k1="-0.25" k2="0.02" k3="0"/>
        </calibration></lens></lensdatabase>)";
        lens_database(dir);
        Probe p;p.kind=FileKind::Raw;p.width=97;p.height=65;
        p.metadata.model="Fixture Camera";p.metadata.lens="Fixture Lens 50mm f/4";
        p.metadata.focal_mm=50;p.metadata.aperture=4;
        auto info=inspect_lens(p);
        require(info.available&&info.distortion&&info.tca&&info.vignetting,"calibration matching/components");
        require(info.focus_distance_assumed,"missing EXIF focus distance must be disclosed");
        p.metadata.extra_exif[0x9206]={5,1,{5,0,0,0,1,0,0,0}};
        info=inspect_lens(p);require(!info.focus_distance_assumed&&info.focus_distance_m==5,"EXIF distance");
        p.metadata.extra_exif.clear();
        FloatImage original;original.width=p.width;original.height=p.height;original.rgb.resize(size_t(p.width)*p.height*3);
        original.raw_metadata.emplace();original.raw_metadata->colour_channels=3;
        // Nonidentity camera transform exposes applying TCA to mixed working primaries.
        original.raw_metadata->camera_to_output={1.2f,-.1f,-.1f,0,-.1f,1.2f,-.1f,0,-.1f,-.1f,1.2f,0};
        for(uint32_t y=0;y<p.height;++y)for(uint32_t x=0;x<p.width;++x) {
            float a=float(x)/float(p.width-1),b=float(y)/float(p.height-1);
            auto* rgb=original.rgb.data()+(size_t(y)*p.width+x)*3;
            rgb[0]=2*a-.3f;rgb[1]=1.5f*b-.2f;rgb[2]=a*b;
        }
        auto base=original;std::string error;require(correct_lens(base,p,error),error.c_str());
        require(p.metadata.lens_correction->applied,"applied status");
        require(base.rgb!=original.rgb,"known distortion must change image");
        require(*std::min_element(base.rgb.begin(),base.rgb.end())<0&&*std::max_element(base.rgb.begin(),base.rgb.end())>1,"headroom was clipped");
        for(int o=1;o<=8;++o) {
            auto input=oriented(original,o),expected=oriented(base,o);auto probe=p;
            probe.width=input.width;probe.height=input.height;probe.metadata.orientation=o;
            require(correct_lens(input,probe,error),error.c_str());
            for(size_t i=0;i<input.rgb.size();++i)require(std::abs(input.rgb[i]-expected.rgb[i])<2e-5f,"EXIF orientation equivariance");
        }
        auto missing=p;missing.metadata.lens="Uncatalogued";
        require(!inspect_lens(missing).available,"unmatched lens must not claim support");
        auto unchanged=original;require(!correct_lens(unchanged,missing,error)&&unchanged.rgb==original.rgb,"unmatched correction must fail unchanged");
        auto bad=original;bad.raw_metadata->camera_to_output.fill(0);
        require(!correct_lens(bad,p,error)&&bad.rgb==original.rgb,"singular camera transform rejected before pixel writes");
        bad=original;bad.rgb.resize(10);require(!correct_lens(bad,p,error),"invalid dimensions rejected");

        // GPU lens parameter planner parity check
        {
            GpuLensPlan plan;
            std::string gerr;
            require(prepare_lens_gpu(p, original.raw_metadata ? &*original.raw_metadata : nullptr, plan, gerr), gerr.c_str());
            require(plan.info.applied && plan.info.distortion && plan.info.tca && plan.info.vignetting, "prepare_lens_gpu flags");
            require(plan.params.dist_model == 1 && plan.params.tca_model == 1 && plan.params.vig_model == 1, "prepare_lens_gpu model ids");
            require_near(plan.params.to_working[0], 1.2, 1e-6, "prepare_lens_gpu to_working");
            require(!prepare_lens_gpu(missing, &*original.raw_metadata, plan, gerr), "prepare_lens_gpu rejects unmatched lens");
        }

        // A persisted manual miss can follow a successful automatic match.
        // Both paths must discard that correction and leave the selection editable.
        for (bool camera_miss : {false, true}) {
            auto manual = p;
            auto& pick = manual.lens_selection.emplace();
            pick.camera = camera_miss ? "Unknown Body" : p.metadata.model;
            pick.lens = camera_miss ? p.metadata.lens : "Unknown Lens 12mm";
            manual.lens_effects.tca = false;
            const auto expected = inspect_lens(manual);
            require(!expected.available && !expected.reason.empty(), "fixture must miss the manual match");
            const auto check_miss = [&](const LensCorrectionInfo& result) {
                require(!result.applied && !result.available && result.profile.empty(),
                        "manual miss must not fall back to EXIF");
                require(result.selection == "manual" && result.requested_lens == pick.lens &&
                        result.requested_camera == pick.camera && result.reason == expected.reason,
                        "manual miss must preserve the selection and diagnostic");
            };
            auto image = original;
            std::string err;
            require(correct_lens(image, manual, err), "manual miss must not block CPU decode");
            require(err.empty() && image.rgb == original.rgb, "manual miss changed CPU pixels");
            check_miss(manual.metadata.lens_correction.value());
            GpuLensPlan plan;
            require(prepare_lens_gpu(p, &*original.raw_metadata, plan, err) && plan.info.applied,
                    "seed applied GPU lens");
            require(prepare_lens_gpu(manual, &*original.raw_metadata, plan, err) && err.empty(),
                    "manual miss must not block GPU decode");
            check_miss(plan.info);
            require(!plan.params.dist_model && !plan.params.tca_model && !plan.params.vig_model,
                    "manual miss reused the previous GPU correction");
        }

        // Expanded tests: direct analytical verification of lensdb::Database + Modifier models.
        {
            lensdb::Database db;
            std::string err;
            const std::string xml = R"(<lensdatabase version="2">
                <mount><name>M &amp; Mount</name><compat>Legacy Mount</compat></mount>
                <camera><maker>CamMaker</maker><model>Cam Body</model><mount>M &amp; Mount</mount><cropfactor>1.5</cropfactor></camera>
                <lens>
                    <maker>LensMaker</maker>
                    <model>Zoom 20-80mm f/2.8</model>
                    <model lang="en">Zoom 20-80mm f/2.8 EN</model>
                    <mount>Legacy Mount</mount>
                    <cropfactor>1.5</cropfactor>
                    <aspect-ratio>16:9</aspect-ratio>
                    <calibration>
                        <distortion model="ptlens" focal="20" a="0.01" b="-0.03" c="0.005" real-focal="19.6"/>
                        <distortion model="ptlens" focal="35" a="0.004" b="-0.015" c="0.002"/>
                        <distortion model="ptlens" focal="50" a="0.001" b="-0.008" c="0.001"/>
                        <distortion model="ptlens" focal="80" a="-0.002" b="-0.002" c="0.0"/>
                        <tca model="poly3" focal="20" vr="1.0005" vb="0.9994" cr="0.0002" cb="-0.0003" br="0.0001" bb="-0.0002"/>
                        <tca model="poly3" focal="50" vr="1.0002" vb="0.9997" cr="0.0" cb="0.0" br="0.00005" bb="-0.00005"/>
                        <vignetting model="pa" focal="20" aperture="2.8" distance="1000" k1="-0.3" k2="0.05" k3="-0.01"/>
                        <vignetting model="pa" focal="50" aperture="4" distance="10" k1="-0.2" k2="0.03" k3="0.0"/>
                        <vignetting model="pa" focal="80" aperture="5.6" distance="1000" k1="-0.1" k2="0.01" k3="0.0"/>
                    </calibration>
                </lens>
                <lens>
                    <maker>LensMaker</maker>
                    <model>Prime 1:1.4 35mm</model>
                    <mount>M &amp; Mount</mount>
                    <calibration>
                        <distortion model="poly5" focal="35" k1="-0.02" k2="0.003"/>
                    </calibration>
                </lens>
                <lens>
                    <maker>LensMaker</maker>
                    <model>Macro 2.0/50</model>
                    <mount>M &amp; Mount</mount>
                    <calibration>
                        <distortion model="acm" focal="50" k1="-0.01" k2="0.001" k3="-0.0001" k4="0.0002" k5="-0.0003"/>
                        <tca model="acm" focal="50" alpha0="1.001" beta0="0.999" alpha1="0.001" beta1="-0.001"
                             alpha2="0.0002" beta2="-0.0002" alpha3="0.0" beta3="0.0" alpha4="0.0001" beta4="-0.0001" alpha5="0.0002" beta5="-0.0002"/>
                    </calibration>
                </lens>
                <lens>
                    <maker>LensMaker</maker>
                    <model>Tele 1.4x</model>
                    <mount>M &amp; Mount</mount>
                    <focal value="100"/>
                    <calibration>
                        <distortion model="poly3" focal="100" k1="-0.02"/>
                    </calibration>
                </lens>
            </lensdatabase>)";
            require(db.load_xml(xml, &err), err.c_str());

            // Entity decoding + lf_strcmp whitespace/case normalization
            const auto* mnt = db.find_mount("  m & mount  ");
            require(mnt != nullptr && mnt->compats.size() == 1 && mnt->compats[0] == "Legacy Mount", "mount compat + entity");
            require(lensdb::lf_strcmp("Cam\tBody ", "cam body") == 0, "lf_strcmp whitespace + case");

            const auto cams = db.find_cameras(nullptr, "CAM BODY");
            require(cams.size() == 1, "camera match");
            const auto* cam = cams[0];

            // GuessParameters focal/aperture checks
            const auto zoom = db.find_lenses(cam, nullptr, "Zoom 20-80mm f/2.8");
            require(zoom.size() == 1, "zoom match");
            require_near(zoom[0].lens->min_focal, 20.0, 1e-4, "guess min_focal");
            require_near(zoom[0].lens->max_focal, 80.0, 1e-4, "guess max_focal");
            require_near(zoom[0].lens->min_aperture, 2.8, 1e-4, "guess min_aperture");
            require_near(zoom[0].lens->aspect_ratio, 16.0 / 9.0, 1e-4, "16:9 aspect-ratio");
            require(zoom[0].lens->model.get() == "Zoom 20-80mm f/2.8 EN", "lang=en get()");

            const auto prime = db.find_lenses(cam, nullptr, "Prime 1:1.4 35mm");
            require(prime.size() == 1, "prime match");
            require_near(prime[0].lens->min_focal, 35.0, 1e-4, "pattern2 focal");
            require_near(prime[0].lens->min_aperture, 1.4, 1e-4, "pattern2 aperture");

            const auto macro = db.find_lenses(cam, nullptr, "Macro 2.0/50");
            require(macro.size() == 1, "macro match");
            require_near(macro[0].lens->min_focal, 50.0, 1e-4, "pattern3 focal");
            require_near(macro[0].lens->min_aperture, 2.0, 1e-4, "pattern3 aperture");

            // Exact & spline-interpolated ptlens + 16:9 hugin rescaling + poly3 TCA analytical parity
            {
                const auto* zl = zoom[0].lens;
                lensdb::CalibDistortion d40;
                require(zl->interpolate_distortion(1.5f, 40.0f, d40), "ptlens spline interp");
                require(d40.model == lensdb::DistortionModel::PtLens, "ptlens model");
                // Analytical real_focal exact check at f=20
                lensdb::CalibDistortion d20;
                require(zl->interpolate_distortion(1.5f, 20.0f, d20), "exact f=20");
                require_near(d20.real_focal, 19.6, 1e-5, "real-focal exact");

                const int W = 120, H = 80;
                lensdb::Modifier mod(*zl, 20.0f, 1.5f, W, H);
                require(mod.enable_distortion() && mod.enable_tca(), "enable ptlens+poly3");
                const float autoscale = mod.auto_scale();
                require(std::isfinite(autoscale) && autoscale > 0.5f && autoscale < 3.0f, "autoscale sane");
                mod.enable_scaling(autoscale);

                std::vector<float> row(size_t(W) * 6);
                require(mod.apply_subpixel_geometry_row(17.0f, W, row.data()), "subpixel row");

                // Independent scalar double-precision computation at pixel x=25, y=17
                const int px = 25, py = 17;
                const double ns = std::hypot(36.0, 24.0) / 1.5 / std::hypot(double(W), double(H)) / 19.6;
                const double cx = double(W - 1) / 2.0 * ns;
                const double cy = double(H - 1) / 2.0 * ns;
                const double hs = 19.6 / (std::hypot(36.0, 24.0) / 1.5 / std::hypot(16.0 / 9.0, 1.0) / 2.0);
                const double d_pt = 1.0 - 0.01 - (-0.03) - 0.005;
                const double a_ = 0.01 * std::pow(hs, 3.0) / std::pow(d_pt, 4.0);
                const double b_ = -0.03 * std::pow(hs, 2.0) / std::pow(d_pt, 3.0);
                const double c_ = 0.005 * hs / std::pow(d_pt, 2.0);
                const double xn = (px * ns - cx) / double(autoscale);
                const double yn = (py * ns - cy) / double(autoscale);
                const double ru2 = xn * xn + yn * yn;
                const double ru = std::sqrt(ru2);
                const double dp = a_ * ru2 * ru + b_ * ru2 + c_ * ru + 1.0;
                const double dx = xn * dp, dy = yn * dp;
                const double expected_gx = (dx + cx) / ns;
                const double expected_gy = (dy + cy) / ns;
                const double dr = std::hypot(dx, dy);
                const double tca_r = 0.0001 * hs * hs * (dx * dx + dy * dy) + 0.0002 * hs * dr + 1.0005;
                const double expected_rx = (dx * tca_r + cx) / ns;
                require_near(row[size_t(px) * 6 + 2], expected_gx, 1e-4, "ptlens+scale G.x");
                require_near(row[size_t(px) * 6 + 3], expected_gy, 1e-4, "ptlens+scale G.y");
                require_near(row[size_t(px) * 6 + 0], expected_rx, 1e-4, "ptlens+poly3_tca R.x");

                // Vignetting PA + IDW interpolation + far-distance rejection
                lensdb::CalibVignetting v_exact, v_mid, v_far;
                require(zl->interpolate_vignetting(1.5f, 20.0f, 2.8f, 1000.0f, v_exact), "vig exact");
                require_near(v_exact.terms[0], -0.3, 1e-5, "vig exact k1");
                require(zl->interpolate_vignetting(1.5f, 35.0f, 3.3f, 20.0f, v_mid), "vig IDW mid");
                require(v_mid.terms[0] < -0.15f && v_mid.terms[0] > -0.35f, "vig IDW range");
                require(!zl->interpolate_vignetting(1.5f, 80.0f, 5.6f, 0.05f, v_far), "vig distance > 1 rejected");
                require(mod.enable_vignetting(2.8f, 1000.0f), "enable vig");
                std::vector<float> gains(size_t(W) * 3, 1.0f);
                require(mod.apply_vignetting_row(0.0f, W, gains.data()), "apply vig row");
                const double vhs = 19.6 / (std::hypot(36.0, 24.0) / 1.5 / 2.0);
                const double x0 = -cx, y0 = -cy;
                const double r2v = x0 * x0 + y0 * y0;
                const double r4v = r2v * r2v, r6v = r4v * r2v;
                const double vc = 1.0 + (-0.3 * std::pow(vhs, 2.0)) * r2v +
                                  (0.05 * std::pow(vhs, 4.0)) * r4v +
                                  (-0.01 * std::pow(vhs, 6.0)) * r6v;
                require_near(gains[0], 1.0 / vc, 1e-5, "vignetting corner gain");
            }

            // Poly5 distortion parity
            {
                const int W = 80, H = 60;
                lensdb::Modifier mod(*prime[0].lens, 35.0f, 1.5f, W, H);
                require(mod.enable_distortion(), "enable poly5");
                std::vector<float> row(size_t(W) * 6);
                require(mod.apply_subpixel_geometry_row(10.0f, W, row.data()), "poly5 row");
                const int px = 12, py = 10;
                const double ns = std::hypot(36.0, 24.0) / 1.5 / std::hypot(double(W), double(H)) / 35.0;
                const double cx = double(W - 1) / 2.0 * ns;
                const double cy = double(H - 1) / 2.0 * ns;
                const double hs = 35.0 / (std::hypot(36.0, 24.0) / 1.0 / std::hypot(1.5, 1.0) / 2.0);
                const double xn = px * ns - cx, yn = py * ns - cy;
                const double r2 = xn * xn + yn * yn;
                const double p5 = 1.0 + (-0.02 * hs * hs) * r2 + (0.003 * std::pow(hs, 4.0)) * r2 * r2;
                require_near(row[size_t(px) * 6 + 2], (xn * p5 + cx) / ns, 1e-4, "poly5 G.x");
            }

            // ACM distortion + ACM TCA parity
            {
                const int W = 60, H = 40;
                lensdb::Modifier mod(*macro[0].lens, 50.0f, 1.5f, W, H);
                require(mod.enable_distortion() && mod.enable_tca(), "enable acm dist+tca");
                std::vector<float> row(size_t(W) * 6);
                require(mod.apply_subpixel_geometry_row(5.0f, W, row.data()), "acm row");
                const int px = 5, py = 5;
                const double ns = std::hypot(36.0, 24.0) / 1.5 / std::hypot(double(W), double(H)) / 50.0;
                const double cx = double(W - 1) / 2.0 * ns;
                const double cy = double(H - 1) / 2.0 * ns;
                const double xn = px * ns - cx, yn = py * ns - cy;
                const double ru2 = xn * xn + yn * yn;
                const double ru4 = ru2 * ru2;
                const double com = 1.0 - 0.01 * ru2 + 0.001 * ru4 - 0.0001 * ru4 * ru2 + 2.0 * (0.0002 * yn - 0.0003 * xn);
                const double dx = xn * com - 0.0003 * ru2;
                const double dy = yn * com + 0.0002 * ru2;
                require_near(row[size_t(px) * 6 + 2], (dx + cx) / ns, 1e-4, "acm dist G.x");
                const double tr2 = dx * dx + dy * dy, tr4 = tr2 * tr2;
                const double tcom = 1.0 + 0.001 * tr2 + 0.0002 * tr4 + 2.0 * (0.0001 * dy + 0.0002 * dx);
                const double rx = 1.001 * (dx * tcom + 0.0002 * tr2);
                require_near(row[size_t(px) * 6 + 0], (rx + cx) / ns, 1e-4, "acm tca R.x");
            }
        }

        // A missing database is an operational failure, even for a manual request.
        lens_database(dir / "not-installed");
        auto manual = p;
        manual.lens_selection.emplace().lens = p.metadata.lens;
        auto image = original;
        GpuLensPlan plan;
        std::string db_error;
        require(!correct_lens(image, manual, db_error) && image.rgb == original.rgb,
                "missing database must still fail CPU correction");
        require(!prepare_lens_gpu(manual, &*original.raw_metadata, plan, db_error),
                "missing database must still fail GPU correction");

        std::cout<<"lens matching, manual misses, EXIF distance, TCA colour transform, float range, 8 orientations, all distortion/TCA/vignetting models and rejection passed\n";
        return 0;
    }catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 1;}
}
