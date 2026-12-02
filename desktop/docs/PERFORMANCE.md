# Performance budgets

What "fast enough" means for the Windows app, where the baseline numbers
come from, and how a regression is caught before a release. The gate cannot
measure a GPU (no Vulkan device on CI); the budget is a measurement you
record, not a unit test that turns red.

## Reference machine

RTX 4070 Laptop (8 GB), Windows 11, a 32.95 MP Sony ARW (4688 × 7028),
Portra 400 on Portra Endura, the static host build. Numbers from another GPU
are useful context, not the budget.

## Baseline (measured 2026-10/11)

| stage | measured | source |
| --- | --- | --- |
| open: RAW → engine ready | 1.21–1.55 s | `WINDOWS-PORT.md`, Verification summary |
| first live frame | 226.7 ms | same |
| preview warm | 34.6 ms | same |
| full frame at view resolution | 158 ms | same |
| TIFF16 export, 32.95 MP | 217 ms | unified export path, `DIFFERENCES.md` |
| batch: three 32.95 MP TIFFs | 18.1 s → 5.8 s (3 lanes) | render-pool measurement |

## Budgets

| budget | target | why |
| --- | --- | --- |
| open: RAW → first live frame | ≤ 1.8 s, live frame ≤ 350 ms | decode dominates; the first frame is what feels like "open" |
| slider step at fit | ≤ 100 ms | below the ~150 ms where dragging feels detached |
| full frame at view resolution | ≤ 400 ms | the quiet-window render after an edit |
| TIFF16 export, 33 MP | ≤ 1.5 s | includes encode and write |
| three-frame batch, 3 lanes | ≤ 8 s | end-to-end wall clock |
| installer | ≤ 220 MB | the ISNet model is the bulk; it is the product decision, not a leak |
| peak VRAM | ≤ 4 GB | leaves room for the desktop on an 8 GB card |
| idle | no render queued | the scheduler cancels and coalesces; an idle app must not re-render |

## How to measure

1. `spk_gate action=engine` says what this machine can build; it cannot
   measure a GPU.
2. In the app: **Settings → Diagnostics → Save diagnostic bundle**; the host
   log carries per-stage timings and the decode/print phases.
3. `film-validation/bench/*` probes cover host throughput, the pool and local
   adjustments.
4. Record the result with `spk_audit write`, naming the commit, the GPU and
   the input file. A failing budget is a claim with verdict `diverges`, not a
   note that disappears.

## When a budget fails

- More than 20 % over on the reference machine: investigate before the
  release, and record the audit.
- This machine drifts (AGENTS.md trap 17): measure interleaved in one session
  and say what else was running.
- A slow render is not a CPU fallback — there is no CPU path. Check the tier,
  the generation and the pool before blaming the GPU.

## What is not budgeted here

- Startup to window (WebView2 and Rust shell): dominated by the webview; the
  splash-to-editor path is measured by the session's own clock.
- Thumbnail import throughput: it is deliberately background and cancellable;
  it must not block the editor, which is a rule, not a number.