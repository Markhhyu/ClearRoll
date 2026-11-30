# Subject segmentation model

`isnet-general-use.onnx` is the general-use ISNet model distributed by the
rembg project (https://github.com/danielgatis/rembg/releases/tag/v0.0.0) and
derived from the IS-Net / DIS work by Xuebin Qin et al.
(https://github.com/xuebinqin/DIS). The model is redistributed unmodified
under the Apache License, Version 2.0. See
https://www.apache.org/licenses/LICENSE-2.0.

The host loads it through ONNX Runtime (MIT License). The runtime DLL and its
third-party notices are shipped beside the host; the headers vendored under
`engine/third_party/onnxruntime/` carry the same MIT license.

The model is optional. When it or `onnxruntime.dll` is absent, the host falls
back to its previous colour/ellipse matte.
