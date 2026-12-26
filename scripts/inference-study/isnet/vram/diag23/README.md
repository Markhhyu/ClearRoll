# DIR-23 static diagnostics

Static synthetic module only.  It reuses the read-only DIR-18/19/21/22 tools
and unchanged DIR-18/19/20/21/22 sources; it never starts a process, compiles,
loads a device, uses the network, reads private images or raw logs, exposes
process/connection information, or writes files.  All dynamic, compile and
test runs remain exclusively under the installed `experiment_gate.py` and the
original `host.lock` + `batch.lock` entry provided by the coordinator.  The
module does not expand the IIR algorithm, relax any original protection, or
replace admission.

## Interface

`interface_list()` is the machine-readable interface and must equal
`interface.json`.  The entry points are:

* P0 analysis: `analyze_telemetry(log, trace=None, control=False)`,
  `same_card_nodes(use, ticks, old, dedicated, shared, adapter, seconds,
  groups=None)`, `window_checks(trace)`, `clock_summary(clocks)`.
* Minimal bounded synthetic fixed-workload diagnostic:
  `fixed_workload_model()`, `fixed_workload_diagnostic(stats_by_version,
  telemetry, trace=None)`, `synthetic_stats()`, `synthetic_panel(
  interference=None)`, `interference_counterexample()`.
* `main()` prints the interface, fixed-workload model, clean diagnostic and
  counterexample as JSON to stdout.

All outputs are anonymous aggregates or synthetic values.  No real device,
private image, raw log, process name, PID table or connection data is read or
emitted.

## P0: reuse the original telemetry tools

`analyze_telemetry` first calls `rates21.diagnostics` (strict binary64 parent
audit and schema), `results19.profile` (same-card node winners, missing
counters, memory changes, cost and skew spreads), `rates21.report`,
`test_oracle19.summarize` and, when the panel contains browser splits,
`browser22.summary`.  With `control=True` it additionally calls
`probe19.review(log, True)`.  Original validators raise on out-of-range or
forged records; missing readings are counted and excluded from votes and are
never reconstructed.

The returned `diag23-p0-analysis-v1` payload separates:

* **same-card NVML/PDH nodes**: engine types, parent group map, winner votes,
  dominant groups, invalid/overflow nodes, per-node over-limit winners and
  per-type winning-node rate/running-time delta spreads (node percentages are
  never summed as whole-card utilization).  `same_card_nodes` exercises
  `load16.join`, `admit18.memory` and `probe19.panel` directly on synthetic
  counter maps: other-adapter labels are excluded, duplicate nodes and aliases
  are rejected, and out-of-range values raise.
* **sampling windows and aliases**: `window_checks` reuses
  `test_oracle19.coverage`, `dir_windows.calibration`,
  `dir_windows.settled_window`, `admit18.window`, `quiet_cont1.quiet` and
  `quiet_cont1.dense`; `clock_summary` summarizes quiet21-style timing
  boundaries.  Alias rejection is enforced by the original node tools and is
  never merged.
* **two GPU reads and missing/out-of-range items**: admission and diagnostic
  GPU readings are reported separately and classified into low busy, low
  frequency high busy (both reads >=15% and diagnostic frequency <=300 MHz),
  missing/incomplete, out-of-range, opposite-side and other points.  Per-sample
  missing counts, incomplete and overflow indices, invalid node counts, retries,
  faults and over-limit winner tallies are separate; `reconstructed` is always
  false.
* **frequency and power**: min/median/max of MHz, watts and GPU busy percent,
  plus the explicit guarantees that low-frequency busy percentage is not
  converted to proportional peak throughput and does not attribute an
  application.
* **sampling self-interference**: wall/thread/skew/interval spreads, median
  sampling cost, vote-window exclusions, high points without votes and window
  warnings.  Skew is a direct-read to PDH acquisition difference, not a sensor
  internal integration window.  Flags are observational and never claim
  causality.

## Minimal bounded synthetic fixed-workload diagnostic

`fixed_workload_model()` reuses `iir22.model_512()` and
`iir22.qualification_checks()` to describe one synthetic 512x512 exact pass
per version `18`, `19`, `20` (no fourth version), with the original 37x341
qualification, 4 MiB streaming caps, 256 MiB resident cap, FP32 byte equality
and copies policy untouched.  The bound is 24 synthetic telemetry samples,
one attempt and one workload unit per version; `dynamic_execution` is false.

`fixed_workload_diagnostic` calls `iir22.fair_compare_512` unchanged (forged
or mismatched stats still raise), validates the bounded synthetic panel
through the original panel tools, checks the fixed workload signature and
reports one of four verdicts: `clean`, `quality_insufficient`,
`telemetry_warning` or `interference`.  Quality insufficiency covers
incomplete sample count, missing/incomplete readings, interval outside the
0.5-2 s vote window, skew/wall limits, invalid node overflow, missing votes,
split or missing expected-group dominance, timeline mismatch/missing inputs
and window/clock/count anomalies.  Telemetry warning covers memory jumps and
external-group dominance (correlation only).  `measured_interference` is
always false without an independent fixed-workload device probe with overlap
and foreground effect; external group dominance is telemetry warning only.
Clean is never granted by the study group merely winning: it requires all 24
samples, complete quality, no telemetry warning, no measured interference, all
high points dominated by the expected study group and all high points voting.
`window_checks` records counts against expected samples and emits
count/state/clock flags; `analyze_telemetry` also reuses
`test_oracle21.timeline(quietRows, samples, clocks)` so quiet rows, diagnostic
source and clocks must share one timeline, and mismatch or missing inputs
produce quality flags.  Each sample `source` must also be a valid 7-item
admission observation matching free/gpu/temp with boolean flags and numeric
cpu; empty or malformed source is quality insufficient and never clean.  `clock_summary` rejects cross-row timestamp
regression.  `admission_authority` is always false; the result is a
diagnostic, not an admission or a causal attribution.

`synthetic_stats()` returns fresh synthetic 512x512 stats from the existing
`iir21` test tool.  `synthetic_panel(interference=None)` returns a bounded
24-point anonymous panel matching the original probe/rates21 schema; optional
interference values are `external_workload`, `sampling_gap`,
`invalid_overflow`, `node_tie` and `memory_jump`.

`interference_counterexample()` returns a clean control, an external
workload counterexample (browser group dominates and is classified only as
`telemetry_warning`, never measured interference), a sampling-gap
counterexample (5.57 s interval plus missing reading) and a stats-forgery
rejection check.  It raises if the expected behaviour is not observed.

## Device-part interface (not authorized)

`device_part_interface()` is a static interface only; device execution is not
authorized and `authorized` / `dynamic_execution` are false.  It fixes the
future independent-review requirements without changing versions `18`, `19`
or `20`: the foreground workload is the same fixed 512x512 exact workload per
version with fixed bytes; arms are `I` (idle), `N` (natural appearance only
after legal admission in the fixed observation segment) and `C` (from idle
add fixed light load in the same process, requiring a second queue and overlap
evidence); `I` and `N` require three consecutive same-type points.  Only
actual timestamp overlap counts (launch order or missing timestamps do not
count), and device timestamp span, foreground launch-to-complete, throughput,
actual queue latency, submit-to-reclaim, nested wait and full exit are recorded
separately, with GPU timestamps or queue latency left null/blank when
unavailable rather than estimated.  The sampling policy requires independent
on/off `ABBABAAB`, legacy 5 ms / 25 ms / warning parity and the per-pair
+/-5% open interval; actual verification is coordinator-computed from real
records.  Any future device run still needs its own authorization,
the coordinator gate and the original locks.

## Device diagnostic source and anonymous recompute

`device_diag.py` generates an isolated C++ host source from the read-only
`iir18_vulkan.cpp` by applying the existing `iir21.instrument('18', source)`
strict-anchor instrumentation and fixed DIR-23 strict-anchor transforms.  It
never writes or compiles; `generate_iir18_source()` returns the source text,
and `validate_generated_source(text)` checks original caps, handshake, output
and iir21 breakdown tokens plus the new anchors.  The generated source keeps
the original 512x512 exact single-run foreground, the 256 MiB cap, the
`DIR10_READY`/`G`/`DIR10_DRAINED`/`X` handshake, the raw FP32 output and the
original `iir18`/`iir21` stats validation.  It adds a same-queue-family second
queue and a single independent 1 MiB `vkCmdFillBuffer` contention that is
off by default; only `--diag-contention` enables it and
`--diag-no-contention` explicitly disables it.  Host timestamps are relative
to the run origin (`steady_clock_relative_ns`), not absolute time.  Device
timestamp support uses the selected queue family's
`VkQueueFamilyProperties.timestampValidBits` (never physical-device limits)
and handles valid-bit masking and wraparound.  Raw ticks are normalized with
a single shift from signed valid-bit relative ticks, so non-overlapping
before/after intervals are not falsely shifted into overlap.  Normalized GPU
timestamps and overlap are floored to integer nanoseconds identically in C++
and Python, and each field is checked exactly so sub-nanosecond periods cannot
make the strict `> 100000 ns` test disagree.  Timestamp deltas must remain
strictly inside half of the valid-bit range; half-range or ambiguous spans are
never used to conclude overlap, and the C++ readback keeps the same protection
by leaving timestamps unavailable instead of claiming overlap.  The foreground
GPU timestamps are read back for every arm I/N/return/C, while contention GPU
timestamps are present only when contention is enabled and readback succeeds.
The foreground primary quantity is computed from the same integer host
timestamp pair (`fg_fence_end_ns - fg_submit_start_ns`), and replay checks it
at output precision rather than with a loose 0.5 ms tolerance.  TOP/BOTTOM
timestamp intersection is only a command-window overlap, not execution-unit
parallelism: `execution_unit_parallelism` stays null and `parallelism_proven`
stays false.  Command-window overlap is computed only from GPU timestamps and
must exceed the fixed 0.1 ms error bound; without usable overlap the run is
`queued_only` and queue latency remains null, while GPU foreground
time/throughput are null only when foreground readback is unavailable.  Fence
wait, queue drain, contention reclaim, combined resource caps and the full
exit path are reported; the foreground stats fields stay unchanged for
existing validation and `vulkan19.instrument()` preserves its original
startup anchors on the generated source.  Stats are written before
`DIR10_DRAINED` and `X`, so `handshake_verification_in_stats` and
`output_verification_in_stats` are false and verification belongs to the
coordinator's separate in-place proof.  Run records declare the three
`prerequisite_policy`, `sampling_policy` and `validation_policy` requirement
objects.  These are explicitly policy-only (`measured_here` and `proves_passed`
are false); actual three consecutive same-type points, `ABBABAAB`, legacy
5 ms / 25 ms / warning parity and per-pair +/-5% open interval are computed
by the coordinator from real records.  C++ stats output uses max_digits10 so
the original iir18/iir21 validators and device_replay recomputation both see
sufficient significant digits.

`device_replay.py` also exposes `normalize_gpu_timestamps` to reproduce the
single-shift valid-bit normalization and command-window overlap from raw
integer ticks.  `validate_run_record` checks fixed work, queue
family, single 1 MiB fill, same-domain timestamps and valid-bit wrap fields,
host-span and nested-wait bounds, command-window overlap recomputation,
fences, drain, reclaim, caps with exact
`combined_peak_bytes == foreground_peak_bytes + contention_allocated_bytes`,
exact registered key sets, strict integer types, bounded anonymous tag format,
exact policy enforcer strings, zero disabled contention idle/wait, contention
submit no later than the foreground fence, half-range timestamp rejection,
prerequisite/sampling/validation policies (checked as conventions only, never
proof of measured passing), handshake/output verification ownership and
nullable fields; unregistered metadata and boolean indices are rejected, and
duplicate detection ignores tags.  `recompute_diagnostic` checks two
independent sets of six blocks in orders INC, ICN, NIC, NCI, CIN, CNI,
requires command-window C overlap above the error bound, checks each block's
return probe strictly within +/-5% of I, applies the positive C/I > 1.05
control first (failure cannot judge N), then N/I (0.95, 1.05) equivalence /
> 1.05 adverse thresholds, labels insensitive / queued_only / n_missing /
inconclusive / discordant cases, requires both sets to agree without pooling,
and reports per-block ms, relative change, throughput change
(`test_rate / i_rate - 1`), median/min/max/nearest-rank p95 and threshold
events.  `dual_batch_ok` is false for queued_only, inconclusive, n_missing and
discordant.  Missing N is reported as missing, never induced;
`recompute_sensitivity` covers the balanced I/C-only IC, CI, CI, IC, IC, CI
check with an independent return recovery probe per pair, never a hardcoded
recovery flag.  These are anonymous diagnostic screens only, not admission.

## P0 anonymous summary driver

`p0_summary.py` is a static read-only driver that runs `analyze_telemetry` on
the named anonymous aggregate records `controlStops22.json` and
`target22.json` in the vram directory.  It never reads raw logs, process or
connection information, private images or a device, and writes no files.  It
reports same-card node votes/peaks, missing and out-of-range counts,
frequency/power spreads, sampling self-interference flags and the original
window checks for the three stopped controls and the target screen.

## Running

All compilation and tests must go through the coordinator-provided
double-lock entry that invokes the installed `experiment_gate.py` while
holding the original `host.lock` and `batch.lock`.  Do not run bare test or
build commands.  Inside that entry, from the `vram` directory, the static
checks are:

```powershell
python -B -m unittest -v diag23.test_diag23
python -B -m diag23.diag23
python -B -m diag23.p0_summary
python -B -m diag23.device_diag
python -B -m diag23.device_replay
```

Temporary outputs, if the coordinator asks for them, belong only in the
coordinator-designated evidence directory outside the repository; this module
writes no files.  Record usage as observed; peak input that is unknown is left
blank rather than estimated.
