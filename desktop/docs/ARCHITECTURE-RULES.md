# Desktop dependency rules

`npm run check` includes the strict dependency check. Production code in
`panels/`, `windows/`, `canvas/` and `export/` uses `ports/`, `platform/`
and app commands for native capabilities. Test files may import the modules
they exercise.

## What this is

This file and `scripts/arch-check.mjs` make the intended boundaries
checkable. The rules are declared once, in the script, and reported in CI
and `npm run check`.

## Run

```bash
cd desktop
npm run arch                          # fails on every violation
node scripts/arch-check.mjs           # reports warning rules without failing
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
| application state | `state/` | `shared/`, `ports/` | `canvas/`, `host/`, `adapters/`, Tauri |
| UI | `canvas/`, `panels/`, `windows/`, `export/` | `state/`, `shared/`, `app/`, `ports/`, `platform/` | `host/`, `adapters/`, Tauri |

## Rules

| id | level | why |
| --- | --- | --- |
| `shared-pure` | error | `shared/` is the pure layer. If it imports React, Tauri or app state it stops being reusable and testable. |
| `no-native-code` | error | The webview talks to the engine through the host protocol; it never imports the Rust shell or `engine/`. |
| `i18n-leaf` | error | Strings are a leaf. They must not depend on state, views or adapters. |
| `state-uses-host` | warn | Target: `state/` calls a host port, not the Tauri adapter. Burn down in W2. |
| `state-uses-ui` | warn | Target: no view dependency in `state/`; zoom/colour maths belong in `shared/` or `domain/`. Burn down in W2. |
| `library-uses-session` | warn | Target: the library does not depend on the editor; opening a collection becomes an app command. Burn down in W2. |
| `ui-uses-native` | error | Views reach the shell through `platform/` and the engine through `ports/`. Static, dynamic and type imports obey this boundary. |
| `state-uses-adapter` | error | `state/` imports ports, never adapters; the composition root picks the implementation. |
| `ui-uses-adapter` | error | Views go through state/commands and ports; adapters are chosen once, in `main.tsx`. |

## Layer debts (cleared 2026-12-02)

`npm run arch` reports **0 errors and 0 warnings** and runs with `--strict`:
every host call in `state/` goes through `HostPort`, the display cache through
`FrameCachePort`, the library's hand-off through `app/openCollection` +
`app/selection`, and the settings windows through `platform/`. The native
menu and display subscriptions use platform wrappers. Interactive and batch
exports use typed engine endpoints. The engine restart action runs through
the application command registry.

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

1. `npm run arch` uses `--strict`, so both warning and error rules fail CI.
2. Add rules that catch a concrete dependency violation.

## Notes

- Why not `dependency-cruiser`: it is the right tool, but it adds a
  dependency and lockfile churn for five rules. The script uses the
  TypeScript parser already installed. Swap it later without changing the
  rule names.
- The engine (`engine/`) has its own module structure and parity gates; this
  file is about `desktop/src` only.
- `desktop/package.json` runs the check as `npm run arch` inside
  `npm run check`, so CI and `spk_gate` see it without extra wiring.
