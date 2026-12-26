# DIR-22 512x512 three-version fair comparison and unpack analysis

Static synthetic module only.  It reuses the read-only DIR-21 tools and the
unchanged DIR-18/19/20 sources; it never starts a process, compiles, loads a
Vulkan device, uses the network, or writes outside this module.  All dynamic
runs remain exclusively under the coordinator `experiment_gate.py`
double-lock.  There is no fourth version: the compared versions are exactly
`18` (full-frame resident), `19` (original streaming) and `20` (improved
batched streaming).

## Fair 512x512 comparison

`fair_compare_512(stats_by_version)` requires exact keys `18`, `19`, `20`
and enforces the same-condition fields: 512x512, `strip_rows=85`, exact mode,
flags 15, active_mask 7, fused_fma true, IIR10IN1 input, raw_f32_le output
and the same 3P output bytes.  It delegates validation/comparison to
`iir21.compare_512`, preserves sync counts (`submissions`, `fence_waits`,
`commands`, `barriers`, `copies`), read/write transfer bytes, host
map/unmap/pack/unpack timings, submit-to-wait/pure-wait, total cost and
device/local/external peaks.  Deltas that need unavailable flags remain
`None` (notably `stream_wall_ms_delta` and
`total_device_plus_external_peak_bytes_delta` against version 18).  The
resident 256 MiB cap and the two streaming 4 MiB actual caps are reported
separately rather than conflated.  Version 18 host stats are only allowed to
omit `copies`: `fair_compare_512` rejects a forged `copies` field on version
18 and reports `copies=None`, `copies_reported=false`, with `copies_model=4`
kept separately; versions 19/20 must report their measured copies (208/46 at
512x512), and missing or mismatched streaming copies are rejected.

`model_512()` wraps the iir21 static 512x512 model with the same fairness
scope and no-fourth-version metadata.  `qualification_checks()` and
`reference_equivalence()` wrap iir21 and preserve the 37x341 primary
qualification, both 4 MiB streaming caps, hard protections, FP32 seam/tail
byte equality and the disconnected reset negative controls.

## Unpack analysis and source evidence

`source_evidence()` reads only named trusted source files read-only; it does
not walk directories.  Its reader rejects symlink path components, rejects
junction path components where the platform exposes `is_junction`, and
rejects resolved paths that escape the trusted base; read failures are
rejected instead of ignored.  It records:

* research hosts `iir18/19/20` contain the host pack/unpack paths:
  `18`'s upload staging pack performs three sequential memcpys
  (coefficients, input frame, old accumulator; `iir18_vulkan.cpp:1200-1204`),
  and readback is one full-frame memcpy (`:1786`, after `vkQueueWaitIdle`;
  upload before `DIR10_READY`); `19` has per-tile
  `pack_horizontal`/`pack_vertical`/`unpack_horizontal`/`unpack_vertical`
  staging lambdas and per-tile map/unmap; `20` has batched persistent-map
  host staging pack/unpack timers;
* the named product IIR sources (`engine/src/pipeline/blur.cpp`,
  `engine/src/core/numeric.hpp`, `engine/src/core/halation_psf.hpp`) contain
  IIR blur but no searched tile-staging symbols
  `pack_horizontal`/`unpack_horizontal`/`pack_vertical`/`unpack_vertical`;
  the symbol search is limited to the five named trusted product files
  (`blur.cpp`, `numeric.hpp`, `halation_psf.hpp`, `local_grade.cpp`,
  `raw_decoder.hpp`), not a broad directory scan;
* the named product `engine/host/local_grade.cpp` (`unpack_ms`/`pack_ms` for local
  RGBA layer conversion) and `engine/src/io/raw_decoder.hpp` (`unpack_ms`/
  `pack_ms` for RAW decode) are unrelated product paths, not IIR tile
  staging unpack.

Conclusion (limited to those named reviewed files and searched symbols):
IIR host tile staging pack/unpack is present in the research hosts
`iir18/19/20`; no matching product IIR tile staging pack/unpack was found in
the named product IIR files for the searched symbols, and the named product
local_grade/RAW unpack/pack timings are unrelated paths.  Version 18's host
unpack is a single full-frame readback memcpy; the evidence and decomposition
make no additional performance attribution beyond the named files/symbols
and the measured/descriptive breakdown.  Because `iir21`
`dir21_breakdown` already decomposes `host_unpack_ms`, calls, bytes, host
map/unmap/pack, read/write transfer, total cost and peaks, no new host
instrumentation is required.  `instrument(version, text)` simply delegates
to `iir21.instrument` and preserves all seven original startup anchors.

`unpack_analysis(stats_by_version)` validates the three 512x512 exact stats
through iir21 and returns per-version `host_unpack_ms`, calls, bytes, share
of total cost and host components, `unpack_bytes_mib`, `unpack_ms_per_mib`,
`unpack_calls_per_mib`, bytes per call, readback transfer bytes and
20-vs-19/20-vs-18/19-vs-18 deltas, together with the source evidence and
research-host-only classification.  The rate unit is **MiB = 1,048,576
bytes**; decimal MB = 1,000,000 bytes is not used.  At 512x512 the unpacked
image bytes are 3 MiB for version 18 and 12 MiB for versions 19/20, so the
per-MiB rates and deltas are computed against 3/12/12 MiB respectively.

## Tests

`test_iir22.py` is static synthetic only.  It checks interface parity,
no-fourth-version rejection, fair comparison and sync/transfer/total-cost
fields, MiB-based unpack rates/deltas, the iir18 copies-field policy and
forged-copy rejection, named-source evidence and missing-evidence/untrusted/
read-failure rejection, 37x341
qualification and 4 MiB caps, FP32 seam/tail and disconnected negative
controls, instrument delegation, package imports with no global `sys.path`
pollution, and keeps normal counterexamples separate from the disconnected
negative controls.  No dynamic build/run, network, device, dispatch,
adjacent/private material access or commit is performed here.
