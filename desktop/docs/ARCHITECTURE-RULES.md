# Desktop dependency rules (W1)

中文摘要：这份文档把桌面端的分层写成可执行的规则，而不是口头约定。
现在有 5 条硬规则（今天全绿）和 5 组“已知债”警告（21 处，W2/W3 逐条烧掉）。
`npm run arch` 已进 `npm run check`；等债清零后把 `--strict` 打开，规则才真正变硬。
规则只约束非测试文件；测试可以 import 被测模块。
它不改变任何行为：W1 只立规则和报告，W2 才开始按规则搬代码。

## What this is

`desktop/src` has grown by feature. That worked, but the import graph now
encodes history rather than intent: the state layer reaches into the Tauri
adapter, the library reaches into the editor, and the editor reaches into the
canvas for zoom maths. None of that is a bug today; all of it is a boundary
that will be expensive to draw later.

This file and `scripts/arch-check.mjs` make the intended boundaries
checkable. The rules are declared once, in the script, and reported in CI
and `npm run check`.

## Run

```bash
cd desktop
npm run arch            # errors fail, known debt warns
node scripts/arch-check.mjs --strict   # known debt fails too (after W2/W3)
```

The check parses every `.ts`/`.tsx` under `src/` with the TypeScript the app
already installs, resolves relative and `@shared/` specifiers, and applies
the rules below. Test files (`*.test.ts`, `*.test.tsx`) are excluded: a test
may import whatever it tests.

## Current module map

| layer | directory | may import | must not import |
| --- | --- | --- | --- |
| pure model | `shared/` | `shared/`, standard JS | React, Tauri, `state/`, `host/`, `canvas/`, `windows/` |
| strings | `i18n/` | `i18n/`, JSON | app state, views, adapters |
| OS adapter | `platform/`, `host/` | `@tauri-apps/*`, `shared/`, sibling adapters | views, `state/` |
| application state | `state/` | `shared/`, **ports (target)** | views (`canvas/`), adapters (`host/`), Tauri |
| UI | `canvas/`, `panels/`, `windows/`, `controls/`, `export/` | `state/`, `shared/`, host *types* | `@tauri-apps/api/core` directly |

`state/` importing `host/` and `canvas/` is the debt this file tracks, not
the target. The target is `ports/` interfaces plus `adapters/`
implementations; W2/W3 move the call sites.

## Rules

| id | level | why |
| --- | --- | --- |
| `shared-pure` | error | `shared/` is the pure layer. If it imports React, Tauri or app state it stops being reusable and testable. |
| `no-native-code` | error | The webview talks to the engine through the host protocol; it never imports the Rust shell or `engine/`. |
| `i18n-leaf` | error | Strings are a leaf. They must not depend on state, views or adapters. |
| `state-uses-host` | warn | Target: `state/` calls a host port, not the Tauri adapter. Burn down in W2. |
| `state-uses-ui` | warn | Target: no view dependency in `state/`; zoom/colour maths belong in `shared/` or `domain/`. Burn down in W2. |
| `library-uses-session` | warn | Target: the library does not depend on the editor; opening a collection becomes an app command. Burn down in W2. |
| `ui-invokes-tauri` | warn | Target: only adapters call `invoke`; windows reach the shell through `platform/`. Burn down in W2. |
| `state-uses-adapter` | error | `state/` imports ports, never adapters; the composition root picks the implementation. |
| `ui-uses-adapter` | error | Views go through state/commands and ports; adapters are chosen once, in `main.tsx`. |

A warning is a promise, not a permission: new code must not add one.

## Known debt (baseline 2026-12-02)

`npm run arch` currently reports **0 errors and 17 known-debt warnings**
(2026-12-02, after the first port slice: `thumbs.ts` and `displayCache.ts`
now read through `ports/`):

- `state-uses-host` (9): `session.ts` (host client and messages), `library.ts`
  (client, transport, pool), `frames.ts` (the image type) and `settings.ts`
  (`invoke`) — these move behind ports in W2.
- `state-uses-ui` (4): `session.ts` → `canvas/zoom` (twice), `frames.ts` and
  `settings.ts` → `canvas/colorSpace`. The maths moves to `shared/` or
  `domain/` in W2.
- `library-uses-session` (2): `library.ts` imports `openCollection` from
  `session.ts`; it becomes an app command in W2.
- `ui-invokes-tauri` (2): `windows/DiagnosticSettings.tsx` and
  `windows/SettingsPages.tsx` call `invoke` for settings/diagnostics; they
  move behind `platform/` in W2.

## Target layers (W2 and later)

```
ui/          React views + view models         (no invoke, no fs)
app/         commands: open/develop/export/import, undo, events
domain/      params, sidecar, geometry, catalog model, stocks (pure TS)
ports/       HostPort, CatalogPort, FilesPort, SettingsPort, SchedulerPort
adapters/    tauri host (framed IPC), browser mock, sqlite catalog
scheduler/   priority, cancel, budget, backpressure (pure TS + mock)
```

The command layer is the future plugin API (L2 scripts, L3 panels). That is
why commands must be plain data with serialisable args and a `CommandContext`
that exposes ports only — never the store, never React. See `PACKS.md` for
the L1 content-pack side of the same plan.

## Policy

1. A new import that trips a warn rule is rejected in review; the counter
   must not go up between W1 and W2.
2. W2 removes `state-uses-ui` and `library-uses-session`; W3 removes
   `state-uses-host` and `ui-invokes-tauri`.
3. When the counter reaches zero, add `--strict` to `npm run arch` and the
   rules become errors by default.
4. Add a rule only when it can fail on a real violation; a rule nobody can
   violate is decoration.

## Notes

- Why not `dependency-cruiser`: it is the right tool, but it adds a
  dependency and lockfile churn for five rules. The script uses the
  TypeScript parser already installed. Swap it later without changing the
  rule names.
- The engine (`engine/`) has its own module structure and parity gates; this
  file is about `desktop/src` only.
- `desktop/package.json` runs the check as `npm run arch` inside
  `npm run check`, so CI and `spk_gate` see it without extra wiring.
