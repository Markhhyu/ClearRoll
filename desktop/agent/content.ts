import { readFile } from 'node:fs/promises';
import { removeTemporary, type Result } from './workspace';

export async function mcpContent(result: Result) {
  try {
    const { contactSheet, ...body } = result.body as Record<string, unknown>;
    const previews = result.previews ?? (result.preview ? [{ path: result.preview }] : []);
    const images: unknown[] = [];
    for (const item of previews) {
      try {
        const bytes = await readFile(item.path);
        if (bytes.length > 32 * 1024 * 1024) throw new Error('Preview exceeds32MiB');
        images.push({ type: 'image', mimeType: 'image/jpeg', data: bytes.toString('base64') });
      } catch (error) {
        const write = body.write as Record<string, unknown> | undefined;
        if (!write || typeof write !== 'object') throw error;
        write.preview = { state: 'failed', error: (error as Error).message };
      }
    }
    const content: unknown[] = [{ type: 'text', text: JSON.stringify(body) }];
    if (contactSheet) content.push({ type: 'image', mimeType: 'image/png', data: contactSheet });
    return content.concat(images);
  } finally {
    await removeTemporary(result);
  }
}
