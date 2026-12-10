export const renderPhaseFields = ['schedule_ms', 'engine_ms', 'transport_ms', 'present_ms'];
export const engineStageFields = ['film', 'print', 'view', 'pack', 'readback'];

export function timingStats(readings) {
  const ms = readings.filter(value => Number.isFinite(value) && value >= 0).sort((a, b) => a - b);
  const percentile = fraction => ms.length ? ms[Math.ceil(ms.length * fraction) - 1] : null;
  return { samples: ms.length, p50_ms: percentile(0.5), p95_ms: percentile(0.95) };
}

export function timingGroups(previous, current) {
  const previousIds = new Set(previous.map(frame => frame.traceId));
  const frames = current.filter(frame => !previousIds.has(frame.traceId));
  const groups = new Map();
  for (const frame of frames) {
    if (frame.status !== 'presented') continue;
    const { tier, width, height, format } = frame;
    const printCache = frame.reprinted === true ? 'hit' : frame.reprinted === false ? 'miss' : 'unknown';
    const key = JSON.stringify([tier, width, height, format, printCache]);
    if (!groups.has(key)) groups.set(key, { tier, width, height, format, printCache, frames: [] });
    groups.get(key).frames.push(frame);
  }
  return {
    frames,
    groups: [...groups.values()].map(({ frames: displayed, ...group }) => ({
      ...group,
      presented: displayed.length,
      timings: Object.fromEntries(renderPhaseFields.map(key => [key, timingStats(displayed.map(frame => frame[key]))])),
      engineStages: Object.fromEntries(engineStageFields.map(key =>
        [key, timingStats(displayed.map(frame => frame.engine_stages_ms?.[key]))])),
      total: timingStats(displayed
        .map(frame => renderPhaseFields.map(key => frame[key]))
        .filter(phases => phases.every(value => Number.isFinite(value) && value >= 0))
        .map(phases => phases.reduce((sum, value) => sum + value, 0))),
    })),
  };
}
