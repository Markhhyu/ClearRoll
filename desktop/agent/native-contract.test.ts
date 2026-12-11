import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { DEFAULT_RECIPES, NAME_TOKENS } from '../src/export/recipes';
import { EMPTY_CATALOG } from '../src/shared/stocks';
import { newSidecar } from '../src/shared/sidecar';
import { LOCAL_MASK_KINDS } from '../src/shared/params.generated';
import { document, fields } from './schema';
import { editPrompt, instructions, tools } from './tools';

describe('native agent contract', () => {
  it('matches the existing CLI and MCP contract', () => {
    const file = new URL('./native-contract.json', import.meta.url);
    expect(JSON.parse(readFileSync(file, 'utf8'))).toEqual({
      tools,
      prompt: editPrompt,
      instructions,
      fields: fields(EMPTY_CATALOG),
      photoDefaults: document(newSidecar()),
      maskKinds: LOCAL_MASK_KINDS,
      defaultRecipes: DEFAULT_RECIPES,
      nameTokens: NAME_TOKENS,
    });
  });
});
