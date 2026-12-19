// Publish numeric observations and synthetic output digests only. Keep local logs,
// wall-clock epochs, machine paths, binary tensors and sampling traces out of Git.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { isDeepStrictEqual } from 'node:util';
import { summarize } from './replay.mjs';

const columns = [
  'position', 'imageId', 'rawMin', 'rawMax', 'preprocessMs', 'runMs', 'normalizeMs',
  'maskMs', 'postprocessMs', 'fullCallMs', 'elapsedMs', 'cpuMs', 'workingSetBytes',
];
const telemetry = ['t', 'busy', 'own', 'mhz', 'ac'];

function pick(obj, keys) {
  return Object.fromEntries(keys.map(key => {
    assert(Object.hasOwn(obj, key), key);
    return [key, obj[key]];
  }));
}

function mapRuns(batch, fn) {
  function pairs(rows) {
    return rows.map(p => ({
      ...pick(p, ['pairIndex', 'order', 'start', 'metrics']),
      armA: fn(p.armA), armB: fn(p.armB),
    }));
  }
  const result = {
    ...pick(batch, ['pins', 'probe', 'preflight', 'batchStatus']),
    aaPairs: batch.aaPairs.map(p => ({ start: p.start, armA1: fn(p.armA1), armA2: fn(p.armA2) })),
    abPairs: pairs(batch.abPairs),
  };
  if (batch.supplement24vs12) result.supplement24vs12 = pairs(batch.supplement24vs12);
  return result;
}

export function encode(batch) {
  const first = batch.aaPairs[0].armA1;
  const commonCall = pick(first.calls[0], [
    'runSucceeded', 'provider', 'cacheHit', 'ellipseSubstituted', 'rawShape',
  ]);
  const common = pick(first, [
    'mode', 'exitCode', 'timeoutTriggered', 'hardwareConcurrency', 'configOverride',
    'diskCacheEnabled', 'maskCacheEnabled', 'actualRunSuccesses', 'cacheHits',
    'ellipseSubstitutions', 'droppedCalls', 'inheritedEnv',
  ]);
  const arms = {};
  function pack(run) {
    assert.deepEqual(pick(run, Object.keys(common)), common);
    const settings = {
      env: pick(run.env, ['CLEARROLL_ORT_THREADS', 'SPEKTRALAB_ORT_THREADS', 'CLEARROLL_ORT_OPT_LEVEL', 'CLEARROLL_ORT_EP']),
      runtime: pick(run.runtime, ['ortVersion', 'ortApiVersion', 'loadedFromOrtDir', 'ortDllSha256']),
      model: pick(run.model, ['name', 'bytes', 'isLfsPointer', 'sha256']),
      execution: pick(run.execution, ['epRequest', 'allowFallback', 'provider', 'fallbackUsed',
        'vramBytes', 'vramMeasured', 'freshSessionPerProcess']),
      ...pick(run, ['build', 'effectiveIntraThreads', 'setters']),
    };
    arms[run.arm] ??= settings;
    assert.deepEqual(arms[run.arm], settings);
    return {
      ...pick(run, ['order', 'arm', 'peakWorkingSetBytes', 'processCpuMs']),
      timing: pick(run.timing, ['sessionOpenMs', 'primaryMs', 'outerWallMs', 'p95FullCallMs']),
      startedAtMs: run.startedAtMs - first.startedAtMs,
      calls: run.calls.map(call => {
        assert.deepEqual(pick(call, Object.keys(commonCall)), commonCall);
        const row = [...columns.map(k => call[k]), ...telemetry.map(k => call.load[k])];
        assert(row.every((x, i) => Number.isFinite(x) || (x === null && columns.length + 3 === i)));
        return row;
      }),
    };
  }
  return { schema: 1, common, commonCall, columns, telemetry, arms, rows: mapRuns(batch, pack) };
}

export function decode(data) {
  assert.equal(data.schema, 1);
  assert.deepEqual(data.columns, columns);
  assert.deepEqual(data.telemetry, telemetry);
  return mapRuns(data.rows, run => ({
    ...data.common, ...data.arms[run.arm], ...run,
    calls: run.calls.map(values => {
      assert.equal(values.length, columns.length + telemetry.length);
      return {
        ...data.commonCall,
        ...Object.fromEntries(columns.map((k, i) => [k, values[i]])),
        load: Object.fromEntries(telemetry.map((k, i) => [k, values[columns.length + i]])),
      };
    }),
  }));
}

if (import.meta.main) {
  const [input, output] = process.argv.slice(2);
  const data = JSON.parse(readFileSync(input, 'utf8'));
  if (output) {
    const packed = encode(data);
    const text = JSON.stringify(packed).replaceAll('],[', '],\n[');
    assert(!/([a-z]:[\\/]|\\\\|\/Users\/|\/home\/|https?:)/i.test(text));
    assert(isDeepStrictEqual(summarize(data), summarize(decode(JSON.parse(text)))));
    writeFileSync(output, text + '\n', { flag: 'wx' });
  } else {
    console.log(JSON.stringify(summarize(decode(data)), null, 2));
  }
}
