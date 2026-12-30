import pkg from '../package.json';
import projectTools from './project-tools.json';
import { Refused } from './schema';

export interface ToolArgs {
  path?: string;
  patch?: unknown;
  preview?: boolean;
  highlight?: number;
  shadow?: number;
  output?: string;
  long_edge?: number;
  recipe?: string;
  folder?: string;
  previewToken?: string;
  token?: string;
  baseline_output?: string;
}

interface Property {
  properties?: Record<string, Property>;
  required?: string[];
  enum?: string[];
  minItems?: number;
  maxItems?: number;
  items?: Property;
  type: string;
  minimum?: number;
  maximum?: number;
  description?: string;
}

const path = { type: 'string', description: 'Absolute path of an existing photograph or half-frame pair.' };
const preview = { type: 'boolean', description: 'Return a small preview (default true).' };

export const photoTools = [
  ['get_schema', 'schema', 'Every editable field, range and read-only rule.', {}, []],
  ['list_stocks', 'stocks', 'Film and paper stock IDs.', {}, []],
  ['list_recipes', 'recipes', 'Saved export recipes.', {}, []],
  ['describe_image', 'info', 'Image dimensions, metadata and processing state.', { path }, ['path']],
  ['get_edit', 'get', 'The edit sections used by the application.', { path }, ['path']],
  [
    'edit_image',
    'edit',
    'Strict JSON merge patch. Invalid fields are refused without writing. Originals are preserved. Pass previewToken or token from compare_preview to apply that bound candidate; direct edits remain available.',
    {
      path,
      patch: { type: 'object' },
      preview,
      previewToken: {
        type: 'string',
        description: 'Opaque compare_preview binding token. Required to bind a compare from another process; validated again under the workspace lock.',
      },
      token: { type: 'string', description: 'Alias of previewToken.' },
    },
    ['path', 'patch'],
  ],
  ['reset_edit', 'reset', 'Reset film, print, grade and geometry; preserve decode.', { path, preview }, ['path']],
  [
    'process_image',
    'process',
    'Mutating write: develop, meter and solve the print filter pack; saves the sidecar, sets solvedEV and clears Y/M offsets. Do not run automatically for read-only inspection; call only when the user explicitly asks.',
    { path, preview },
    ['path'],
  ],
  ['measure_latitude', 'latitude', 'Measure the scene and medium latitude and suggested pull-backs.', { path }, ['path']],
  [
    'place_scene',
    'place',
    'Apply Scene Placement only if the engine Fit accepts it.',
    {
      path,
      highlight: { type: 'number', minimum: 0, maximum: 6 },
      shadow: { type: 'number', minimum: 0, maximum: 6 },
      preview,
    },
    ['path', 'highlight', 'shadow'],
  ],
  [
    'analyze_image',
    'analyze',
    'Read-only quantitative pixel analytics (RGB mean/stdDev, luma percentiles, clipping, channel spread).',
    { path, long_edge: { type: 'integer', minimum: 64, maximum: 1024 } },
    ['path'],
  ],
  [
    'compare_preview',
    'compare',
    'Non-destructive A/B comparison of current edits vs a candidate JSON merge patch without saving. Returns a binding token, a comparable diff and matched baseline/candidate previews.',
    {
      path,
      patch: { type: 'object' },
      output: { type: 'string' },
      baseline_output: { type: 'string', description: 'Optional explicit path for the baseline preview. The candidate preview keeps output/-o; no extra permanent file is created unless this is set.' },
      long_edge: { type: 'integer', minimum: 64, maximum: 2048 },
      preview,
    },
    ['path', 'patch'],
  ],
  [
    'preview_image',
    'preview',
    'Render a small finished sRGB JPEG.',
    { path, output: { type: 'string' }, long_edge: { type: 'integer', minimum: 64, maximum: 4096 } },
    ['path'],
  ],
  [
    'export_image',
    'export',
    'Write with a named saved recipe. Export only when requested.',
    { path, recipe: { type: 'string' }, folder: { type: 'string' } },
    ['path'],
  ],
].map(([name, command, description, properties, required]) => ({
  name: name as string,
  command: command as string,
  description: description as string,
  inputSchema: {
    type: 'object',
    properties: properties as Record<string, Property>,
    required: required as string[],
    additionalProperties: false,
  },
}));

export const tools = [...photoTools, ...projectTools.map((tool) => ({
  ...tool, inputSchema: { ...tool.inputSchema, properties: Object.fromEntries<Property>(Object.entries(tool.inputSchema.properties)) },
}))];

function checkLiveValue(p: Property, value: unknown, key: string) {
  if (p.type === 'array') {
    if (!Array.isArray(value) || value.length < (p.minItems ?? 0) || value.length > (p.maxItems ?? Infinity)) {
      throw new Refused('Invalid list: ' + key);
    }
    if (p.items) for (const v of value) checkLiveValue(p.items, v, key);
  } else if (p.type === 'object') {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Refused('Invalid object: ' + key);
    for (const field of p.required ?? []) if (!Object.hasOwn(value, field)) throw new Refused('Missing ' + field);
    for (const [field, v] of Object.entries(value)) {
      if (!p.properties || !Object.hasOwn(p.properties, field)) throw new Refused('Unknown argument: ' + field);
      checkLiveValue(p.properties[field]!, v, key + '.' + field);
    }
  } else if (p.type === 'integer') {
    if (typeof value !== 'number' || !Number.isInteger(value) || value < (p.minimum ?? -Infinity) || value > (p.maximum ?? Infinity)) {
      throw new Refused('Invalid range for ' + key);
    }
  } else if (p.type === 'string' && (typeof value !== 'string' || !value.trim() || value.includes('\0') || (p.enum && !p.enum.includes(value)))) {
    throw new Refused('Invalid value for ' + key);
  }
}

export function checkTool(name: string, args: unknown): ToolArgs {
  const tool = tools.find((t) => t.name === name);
  if (!tool) throw new Refused('Unknown tool: ' + name);
  if (!args || typeof args !== 'object' || Array.isArray(args)) throw new Refused('Arguments must be an object.');
  const a = args as Record<string, unknown>;
  for (const key of tool.inputSchema.required) {
    if (!(key in a)) throw new Refused(`${name} needs ${key}.`);
  }
  for (const [key, value] of Object.entries(a)) {
    const p = Object.hasOwn(tool.inputSchema.properties, key) ? tool.inputSchema.properties[key] : undefined;
    if (!p) throw new Refused(`Unknown argument: ${key}`);
    if (name.startsWith('live_')) checkLiveValue(p, value, key);
    const badType =
      p.type === 'array' ? !Array.isArray(value) : p.type === 'object'
        ? !value || typeof value !== 'object' || Array.isArray(value)
        : p.type === 'integer'
          ? !Number.isInteger(value)
          : typeof value !== p.type;
    if (badType) {
      throw new Refused(`Invalid ${key}: expected ${p.type}.`);
    }
    if (
      typeof value === 'number' &&
      (!Number.isFinite(value) ||
        (p.minimum !== undefined && value < p.minimum) ||
        (p.maximum !== undefined && value > p.maximum))
    ) {
      throw new Refused(`Invalid range for ${key}.`);
    }
    if (typeof value === 'string' && (!value || value.includes('\0'))) throw new Refused(`Invalid ${key}.`);
  }
  return a as ToolArgs;
}

export const instructions =
  'ClearRoll develops film and prints onto paper. Start read-only: read describe_image, get_edit and get_schema, and use analyze_image, preview_image, compare_preview and measure_latitude. process_image is a mutating write that develops, solves the print filter pack, saves the sidecar, sets solvedEV and clears Y/M offsets; never run it automatically during inspection or review, and call it only when the user explicitly asks. compare_preview returns a binding token for source, active variant, sidecar revision, candidate, permissions and resolved materials; edit_image accepts previewToken or token, and a separate CLI process needs the explicit token to bind a previous compare. Scene Placement must pass place_scene. Nothing overwrites an original. Export only when requested. Agent access is controlled by Settings > Agents; turning it off refuses the next call.';

export const promptTemplate =
  'Edit {path} to match: {instruction}. Read describe_image, get_edit and get_schema; inspect with analyze_image, preview_image, compare_preview and measure_latitude. Do not run process_image automatically because it writes the sidecar; call it only when the user explicitly asks to develop, meter or solve. Inspect each preview before refining and pass the compare_preview token for a bound edit.';

export const editPrompt = {
  name: 'edit_photo',
  title: 'Edit a photo from one sentence',
  description: 'Edit a photograph with film, paper and physical controls.',
  arguments: [
    { name: 'path', description: 'Image path', required: true },
    { name: 'instruction', description: 'Desired look', required: true },
  ],
};

export async function mcp<R>(
  input: unknown,
  call: (name: string, args: ToolArgs) => Promise<R>,
  image: (result: R) => Promise<unknown[]>,
  blockComparison: (path: string) => void,
) {
  const message = input as { id?: unknown; jsonrpc?: string; method?: string; params?: Record<string, unknown> };
  if (!message || typeof message !== 'object' || Array.isArray(message)) {
    return { jsonrpc: '2.0', id: null, error: { code: -32600, message: 'Invalid Request' } };
  }
  if (!('id' in message)) return null;
  const result = (r: unknown) => ({ jsonrpc: '2.0', id: message.id, result: r });
  const error = (code: number, text: string) => ({ jsonrpc: '2.0', id: message.id, error: { code, message: text } });
  if (message.jsonrpc !== '2.0' || typeof message.method !== 'string') return error(-32600, 'Invalid Request');
  const p = message.params ?? {};
  switch (message.method) {
    case 'initialize':
      return result({
        protocolVersion: '2025-06-18',
        capabilities: { tools: {}, prompts: {} },
        serverInfo: { name: 'clearroll', title: 'ClearRoll', version: pkg.version },
        instructions,
      });
    case 'ping':
      return result({});
    case 'tools/list':
      return result({ tools: tools.map(({ command: _command, ...t }) => t) });
    case 'tools/call':
      if (typeof p.name !== 'string') return error(-32602, 'tools/call needs a name');
      try {
        const a = checkTool(p.name, p.arguments ?? {});
        const r = await call(p.name, a);
        return result({ content: await image(r), isError: false });
      } catch (e) {
        // The stdio loop is serial. Invalidate before the next call, including
        // failures before dispatch or while assembling the two image blocks.
        const path = (p.arguments as { path?: unknown } | null)?.path;
        if (p.name === 'compare_preview' && typeof path === 'string') blockComparison(path);
        const candidateDetails = (e as Error & { outcome?: Record<string, unknown>; details?: Record<string, unknown> }).outcome
          ?? (e as Error & { details?: Record<string, unknown> }).details;
        const details = candidateDetails && typeof candidateDetails === 'object' && !Array.isArray(candidateDetails)
          && ('write' in candidateDetails || 'export' in candidateDetails || 'registration' in candidateDetails)
          ? candidateDetails
          : undefined;
        if (details && typeof details === 'object' && !Array.isArray(details)) {
          const value = {
            ok: false,
            refused: e instanceof Refused,
            error: (e as Error).message,
            ...details,
          };
          return result({
            content: [{ type: 'text', text: JSON.stringify(value) }],
            structuredContent: value,
            isError: true,
          });
        }
        return result({
          content: [{ type: 'text', text: (e instanceof Refused ? 'Refused: ' : 'Failed: ') + (e as Error).message }],
          isError: true,
        });
      }
    case 'prompts/list':
      return result({ prompts: [editPrompt] });
    case 'prompts/get': {
      if (p.name !== 'edit_photo') return error(-32602, 'No such prompt');
      const a = (p.arguments ?? {}) as Record<string, unknown>;
      return result({
        description: editPrompt.description,
        messages: [
          {
            role: 'user',
            content: {
              type: 'text',
              text: promptTemplate
                .replaceAll('{path}', String(a.path ?? '<path>'))
                .replaceAll('{instruction}', String(a.instruction ?? '')),
            },
          },
        ],
      });
    }
    default:
      return error(-32601, 'Method not found');
  }
}
