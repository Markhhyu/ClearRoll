// Offline final gate. Deliberately do not echo flagged keys or values.
import { readFileSync } from 'node:fs';
import { scanPrivacyLeaks } from './oracle/verifier.mjs';
try {
  const input = readFileSync(0);
  if (input.length > 4 * 1024 * 1024 || !scanPrivacyLeaks(JSON.parse(input)).ok) process.exitCode = 1;
} catch {
  process.exitCode = 1;
}
