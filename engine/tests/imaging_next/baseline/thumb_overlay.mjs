// Runs in Node. Refuse drift before serving any transformed source.
import { createHash } from 'node:crypto';
import { lane } from './thumb_lane.mjs';

const pins = {
  'thumbs.ts': '34afb65a1ebbf67c7632fe7f51d28bbb68d65e79',
  'session.ts': '756700bef8ccb4a3811576d145d645a0528bf00a',
  'sessionRuntime.ts': '20967671268542e57bfedbdb2d1815eb57fff8d4',
  'renderScheduler.ts': '45d8688b69d620fcacda03295f37b70ee44a4e36'
};

export function transform(source, id) {
  const file = Object.keys(pins).find(k => id.endsWith('/src/state/' + k));
  if (!file) return;
  source = source.replaceAll('\r\n','\n');
  const git = createHash('sha1').update('blob '+Buffer.byteLength(source)+'\0').update(source).digest('hex');
  if (git !== pins[file]) throw Error('source drift ' + file);
  if (file === 'renderScheduler.ts') return source;
  if (file === 'thumbs.ts') return source.replace('  isFilmCanvas(path:',
    '  peekPrint(path:string) { const e=this.map.get(path); return e?.print ? e.url : null; }\n  isFilmCanvas(path:');
  if (file === 'sessionRuntime.ts') {
    if (source.split('await refreshThumb();').length !== 4) throw Error('completion sites');
    return source
      .replace('pendingLive = null;', 'window.__thumb.cancel(); pendingLive = null;')
      .replace('const r = await renderForView(sid, detail', 'window.__thumb.admitted(); const r = await renderForView(sid, detail')
      .replaceAll('await refreshThumb();',
        'if (window.__thumb.detached) void refreshThumb(); else await refreshThumb();');
  }
  const start = source.indexOf('async function refreshThumb()');
  const stop = source.indexOf('// ----', start);
  if (start < 0 || stop < start || source.split('  refreshThumb, scheduleLatitudeRefresh,').length !== 2)
    throw Error('session sites');
  const refresh = source.slice(start,stop)
    .replace('refreshThumb()', 'refreshThumb(ticket)')
    .replace('if (gen !==', 'if (!thumbLane.current(ticket) || gen !==')
    .replace('if (url && gen', 'if (url && thumbLane.current(ticket) && gen')
    .replace('set({ thumbVersion:', 'ticket.committed = true; ticket.url = url; set({ thumbVersion:')
    .replace('else if (url) URL.revokeObjectURL(url);',
      'else if (url) { thumbLane.stale(); URL.revokeObjectURL(url); thumbLane.revoked(); } else ticket.failed = true;')
    .replace('} catch {', '} catch { ticket.failed = true;');
  const setup = `
import { geometryInNegative as thumbNegative } from '@shared/filmEdge';
const thumbBlocked = s => s.batchExporting || s.redecoding ||
  (s.tool === 'crop' && thumbNegative(s.sidecar.params,s.gate,s.sidecar.noFilm)) ||
  ['restarting','failed'].includes(s.hostState.phase);
const thumbLane = window.__thumb = (${lane.toString()})({
  get, scheduler:renderScheduler, refresh:refreshThumb, lookup:path=>thumbs.peekPrint(path), blocked:thumbBlocked
});
sessionStore.subscribe((s,p)=>{
  if (s.engineSession!==p.engineSession || s.selection!==p.selection || thumbBlocked(s)) thumbLane.cancel();
});
`;
  return (source.slice(0,start) + refresh + source.slice(stop))
    .replace('  refreshThumb, scheduleLatitudeRefresh,', '  refreshThumb: () => thumbLane.submit(), scheduleLatitudeRefresh,')
    .replace('export async function openFolder(dir: string) {', '$& thumbLane.cancel();')
    .replace('async function closeEngineSession() {', '$& thumbLane.cancel();')
    .replace(/export async function select\(path:.*Promise<void> \{/, '$& thumbLane.cancel();')
    + setup;
}
