// borders.ts — the paper-border catalogue, built-ins plus installed border packs.

import { createStore } from 'zustand/vanilla';
import { useStore } from 'zustand';
import {
  allPaperStyles,
  activeReplacementBorder,
  framePaperStyle,
  INSTANT_PAPER_GROUPS,
  INSTANT_PAPER_STYLES,
  registerPackPaperStyles,
  type InstantPaperGroup,
  type InstantPaperPattern,
  type InstantPaperStyle,
} from '@shared/instantFrame';
import type { PackRef } from '@shared/sidecar';
import { packPort, type PackBorder } from '../ports/packs';

const GROUPS = new Set<string>(INSTANT_PAPER_GROUPS.map((group) => group.id));
const PATTERNS = new Set<InstantPaperPattern>(['solid', 'gradient', 'stripes', 'rainbow', 'dots', 'checker', 'pinstripe']);
const BUILTIN = new Set(INSTANT_PAPER_STYLES.map((style) => style.id));

function rgb(value: unknown): [number, number, number] | null {
  if (!Array.isArray(value) || value.length !== 3) return null;
  if (!value.every((n) => typeof n === 'number' && Number.isFinite(n) && n >= 0 && n <= 255)) return null;
  return [value[0]!, value[1]!, value[2]!];
}

function styleOf(entry: PackBorder): InstantPaperStyle | null {
  const s = entry.style as Record<string, unknown> | null;
  if (!s || typeof s !== 'object') return null;
  const id = typeof s.id === 'string' ? s.id.trim() : '';
  if (!id || BUILTIN.has(id)) return null;
  const name = s.name as Record<string, unknown> | null;
  if (!name || typeof name.en !== 'string' || typeof name.zh !== 'string') return null;
  const group = typeof s.group === 'string' && GROUPS.has(s.group) ? s.group as InstantPaperGroup : null;
  const base = rgb(s.base), accent = rgb(s.accent), ink = rgb(s.ink);
  const pattern = typeof s.pattern === 'string' && PATTERNS.has(s.pattern as InstantPaperPattern) ? s.pattern as InstantPaperPattern : null;
  if (!group || !base || !accent || !ink || !pattern) return null;
  const frequency = typeof s.frequency === 'number' && Number.isFinite(s.frequency) ? s.frequency : 0;
  const duty = typeof s.duty === 'number' && Number.isFinite(s.duty) ? s.duty : 0;
  return { id, name: { en: name.en, zh: name.zh }, group, base, accent, ink, pattern, frequency, duty,
    pack: { id: entry.pack.id, version: entry.pack.version } };
}

const store = createStore<{ styles: InstantPaperStyle[] }>(() => ({ styles: allPaperStyles() }));

export const usePaperStyles = <T,>(selector: (s: { styles: InstantPaperStyle[] }) => T): T => useStore(store, selector);

/** Subscribe to the catalogue, including when a retained version is reinstalled. */
export function useFramePaperStyle(id: string | undefined, ref?: PackRef): InstantPaperStyle | undefined {
  return useStore(store, () => framePaperStyle(id, ref));
}

export function useReplacementBorder(id: string | undefined, ref?: PackRef): PackRef | undefined {
  return useStore(store, () => activeReplacementBorder(id, ref));
}

let revision = 0;

export async function bootPackBorders(): Promise<void> {
  const generation = ++revision;
  const entries = await packPort().borders().catch(() => [] as PackBorder[]);
  if (generation !== revision) return;
  const styles: InstantPaperStyle[] = [];
  const retained: InstantPaperStyle[] = [];
  const seen = new Set<string>();
  for (const entry of entries) {
    const style = styleOf(entry);
    if (!style) continue;
    if (entry.active === false || seen.has(style.id)) {
      retained.push(style);
      continue;
    }
    seen.add(style.id);
    styles.push(style);
  }
  registerPackPaperStyles(styles, retained);
  store.setState({ styles: allPaperStyles() });
}