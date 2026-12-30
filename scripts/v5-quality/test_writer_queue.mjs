import { mkdtempSync } from 'node:fs';
import { join } from 'node:path';
import { loadProduct } from './print_style.mjs';
import { queueTrial } from './writer_queue.mjs';

const scratch = process.argv[2];
const api = await loadProduct(scratch, { persistence: true });
const deadline = setTimeout(() => process.exit(81), 18000);
for (const when of ['before', 'during', 'missing', 'after', 'race']) {
  await queueTrial(api, mkdtempSync(join(scratch, 'queue-')), when);
}
clearTimeout(deadline);
