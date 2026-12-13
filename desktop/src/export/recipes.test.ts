import { describe, expect, it } from 'vitest';
import { DEFAULT_RECIPES, editRecipe, decodeRecipes, hostFormat, recipeList, recipeSummary, resolveTarget, stem, stockToken } from './recipes';

const ctx = { originalName: 'image_1', filmStock: 'Portra_400', printStock: 'Vision_2383', date: new Date(2026, 9, 6) };

describe('export recipes', () => {
  it('names a file from the chosen tokens in the row order', () => {
    const r = DEFAULT_RECIPES[0]!;
    expect(stem(r, ctx)).toBe('image_1_Portra_400_Vision_2383');
    const dated = { ...r, naming: { ...r.naming, tokens: ['date', 'originalName'] as const, order: ['date', 'originalName', 'filmStock', 'printStock'] as const } };
    expect(stem(dated as never, ctx)).toBe('2026-10-06_image_1');
    expect(stem({ ...r, naming: { ...r.naming, tokens: ['filmStock'] } }, { ...ctx, filmStock: '' })).toBe('image_1');
    expect(stem(r, { ...ctx, originalName: 'a/b:c' })).toContain('a-b-c');
  });

  it('a stock name becomes a token', () => {
    expect(stockToken('Kodak Portra 400')).toBe('Portra_400');
    expect(stockToken('Kodak Professional Portra Endura')).toBe('Portra_Endura');
  });

  it('existing files: suffix, overwrite, skip', async () => {
    const taken = new Set(['/o/x.jpg', '/o/x-2.jpg']);
    const exists = async (p: string) => taken.has(p);
    const join = (d: string, n: string) => `${d}/${n}`;
    expect(await resolveTarget('/o', 'x', 'jpg', 'addSuffix', exists, join)).toEqual({ path: '/o/x-3.jpg', overwrite: false });
    expect(await resolveTarget('/o', 'x', 'jpg', 'overwrite', exists, join)).toEqual({ path: '/o/x.jpg', overwrite: true });
    expect(await resolveTarget('/o', 'x', 'jpg', 'skip', exists, join)).toBeNull();
    expect(await resolveTarget('/o', 'y', 'jpg', 'skip', exists, join)).toEqual({ path: '/o/y.jpg', overwrite: false });
  });

  it('host formats', () => {
    expect(DEFAULT_RECIPES.map(hostFormat)).toEqual(['jpeg', 'tiff16', 'png', 'tiff16']);
  });

  it('offers the HDR Cineon DI as a wide-latitude entry', () => {
    const di = DEFAULT_RECIPES.find((r) => r.format === 'di')!;
    expect(di.name).toContain('HDR');
    expect(di.name).toContain('wide latitude');
    expect(recipeSummary(di)).toContain('Cineon');
    expect(hostFormat(di)).toBe('tiff16');
  });

  it('keeps a watermark in the recipe', () => {
    const watermark = { text: 'SPK', position: 'bottom-right' as const, opacity: 0.6, size: 0.035 };
    const recipes = decodeRecipes([{ ...DEFAULT_RECIPES[0], watermark }]);
    const r = recipes.find((recipe) => recipe.watermark);
    expect(r?.watermark).toEqual(watermark);
  });

  it('reads a hand-edited file leniently', () => {
    expect(decodeRecipes('nonsense')).toBe(DEFAULT_RECIPES);
    const r = decodeRecipes([{ name: 'Mine', format: 'png', naming: { tokens: ['bogus'] } }]);
    expect(r[0]!.name).toBe('Mine');
    expect(r[0]!.naming.order).toHaveLength(4);
  });
});


it('editing a built-in recipe creates a selected custom copy; the original still means its name', () => {
  const original = structuredClone(DEFAULT_RECIPES);
  const edited = editRecipe(original, 0, { format: 'png', bitDepth: 8, colorSpace: 'sRGB' });
  expect(edited.recipes[0]).toEqual(DEFAULT_RECIPES[0]);
  expect(edited.current).toBe(original.length);
  expect(edited.recipes[edited.current]).toMatchObject({ format: 'png', colorSpace: 'sRGB' });
  expect(edited.recipes[edited.current]!.id).not.toBe(DEFAULT_RECIPES[0]!.id);
  const again = editRecipe(edited.recipes, edited.current, { quality: 100 });
  expect(again.recipes).toHaveLength(edited.recipes.length);
  expect(again.recipes[again.current]!.quality).toBe(100);
});
it('restores a previously changed built-in without losing its custom settings', () => {
  const restored = decodeRecipes([{ ...DEFAULT_RECIPES[0], format: 'png', colorSpace: 'sRGB' }]);
  expect(restored.find((r) => r.id === 'jpeg-p3')).toEqual(DEFAULT_RECIPES[0]);
  expect(restored.some((r) => r.id !== 'jpeg-p3' && r.format === 'png' && r.colorSpace === 'sRGB')).toBe(true);
});

it('does not fork a built-in when the chosen settings are unchanged', () => {
  const same = editRecipe(DEFAULT_RECIPES, 0, { format: 'jpeg', bitDepth: 8, folder: { kind: 'besideOriginal' } });
  expect(same.recipes).toBe(DEFAULT_RECIPES);
  expect(same.current).toBe(0);
  expect(editRecipe(DEFAULT_RECIPES, 1, { tiffCompression: 'none', embedsPreview: false }).recipes).toBe(DEFAULT_RECIPES);
});

it('reuses the same automatic copy and returns to the built-in when the edit is undone', () => {
  const first = editRecipe(DEFAULT_RECIPES, 0, { quality: 85 });
  const repeated = editRecipe(first.recipes, 0, { quality: 85 });
  expect(repeated.current).toBe(first.current);
  expect(repeated.recipes).toBe(first.recipes);
  const original = editRecipe(repeated.recipes, repeated.current, { quality: 92 });
  expect(original.recipes).toEqual(DEFAULT_RECIPES);
  expect(original.current).toBe(0);
});

it('keeps named recipes and explicit copies even if their settings match a built-in', () => {
  const base = DEFAULT_RECIPES[0]!;
  const mine = { ...base, id: 'custom-' + crypto.randomUUID(), name: 'Delivery', quality: 80 };
  const copy = { ...mine, id: 'r1234', name: base.name + ' (custom)' };
  const originals = [...DEFAULT_RECIPES, mine, copy];
  for (const index of [4, 5]) {
    const edit = editRecipe(originals, index, { quality: base.quality });
    expect(edit.recipes).toHaveLength(originals.length);
    expect(edit.recipes[edit.current]?.id).toBe(originals[index]!.id);
  }
});

it('keeps one working copy per built-in without overwriting older destinations or renamed recipes', () => {
  const jpeg = DEFAULT_RECIPES[0]!;
  const legacy = { ...jpeg, id: 'custom-' + crypto.randomUUID(), name: jpeg.name + ' (custom)', subfolder: 'SpektraLab' };
  const initial = editRecipe([...DEFAULT_RECIPES, legacy], 0, { quality: 80 });
  const edited = editRecipe(decodeRecipes(initial.recipes), 0, { quality: 77 });
  expect(edited.recipes).toHaveLength(6);
  expect(edited.recipes[4]).toEqual(legacy);
  expect(edited.recipes[edited.current]).toMatchObject({ id: initial.recipes[initial.current]!.id, quality: 77 });
  const named = editRecipe(edited.recipes, edited.current, { name: 'Small files' });
  const next = editRecipe(named.recipes, 0, { quality: 70 });
  expect(next.recipes[named.current]).toMatchObject({ name: 'Small files', quality: 77 });
  expect(next.recipes[next.current]!.id).not.toBe(named.recipes[named.current]!.id);
});

it('prefers a built-in even if a duplicate precedes it and preserves watermarks and explicit pack copies', () => {
  const base = DEFAULT_RECIPES[0]!;
  const copy = { ...base, id: 'custom-' + crypto.randomUUID(), name: base.name + ' (custom)' };
  const pack = { ...copy, id: 'pack-' + crypto.randomUUID() };
  const marked = { ...copy, id: 'custom-recovered-0', watermark: {
    text: 'Credit', position: 'center' as const, opacity: 0.5, size: 0.04,
  } };
  const list = recipeList([copy, base, marked, pack], copy.id);
  expect(list).toEqual({ recipes: [base, marked, pack], last: base.id });
  expect(recipeList(list.recipes, list.last)).toEqual(list);
});
