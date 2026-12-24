// Offline, single-ticket, successfully settled edits only. Integer microseconds.
// A right-censored, cancelled, or ambiguous trace cannot become a zero-cost edit.
function requireThat(ok) {
  if (!ok) throw Error('invalid edit evidence');
}
const time = n => Number.isSafeInteger(n) && n >= 0;
const positive = n => time(n) && n > 0;
function ordered(values) {
  requireThat(Array.from(values).every((v,i) => time(v) && (!i || v >= values[i-1])));
}
function exact(obj, keys) {
  requireThat(obj && Object.keys(obj).length === keys.length && keys.every(k => Object.hasOwn(obj,k)));
}
const identity = ['process','session','generation','frame','ticket','action'];
const stages = ['start','live','full','enqueue','begin','send','receive','encode','encoded',
  'commit','drained','settled','next'];
const host = ['accepted','queued','popped','locked','dispatch','finished','replied'];

// Each event is [sequence, ...identity, kind, tick]. Process and action are
// anonymous ordinals, never OS IDs. Array order is acquisition order.
export function partition({events, wake, native, overflow}) {
  requireThat(overflow === 0 && Array.isArray(events) && events.length === stages.length);
  requireThat(Array.isArray(events[0]));
  const id = Array.from(events[0].slice(1, 7));
  requireThat(id.length === identity.length && id.every(positive));
  const t = Object.create(null);
  for (const [i,row] of events.entries()) {
    requireThat(Array.isArray(row) && row.length === 9 && row[0] === i+1 &&
      id.every((v,j) => row[j+1] === v) && stages.includes(row[7]) && !(row[7] in t));
    t[row[7]] = row[8];
  }
  ordered(events.map(row => row[8]));
  ordered([t.start,t.live,t.full,t.settled,t.next]);
  ordered([t.start,t.enqueue,t.begin,t.send,t.receive,t.encode,t.encoded,t.commit,t.drained,t.settled]);
  const window = (a,b) => Math.max(0,Math.min(t.next,b)-Math.max(t.full,a));
  const intervals = [[t.enqueue,t.begin],[t.send,t.receive],[t.encode,t.encoded],
    [t.encoded,t.commit],[t.commit,t.drained],[t.drained,t.settled],[t.settled,t.next]];
  const slices = intervals.map(([a,b]) => window(a,b));
  const observed = slices.reduce((a,b) => a+b,0);
  const post = t.next-t.full;
  let late = 0, overlap = 0, last = t.start;
  // One serial stream of scheduled wakeups. Lateness can overlap the RPC.
  // This is timer slippage, never a claim of GC or runnable thread time.
  requireThat(Array.isArray(wake) && wake.length <= 4096);
  for (const row of wake) {
    requireThat(Array.isArray(row) && row.length === 2);
    const [due,actual] = row;
    ordered([last,due,actual,t.next]);
    last = actual;
    late += window(due,actual);
    for (const [a,b] of intervals) overlap += window(Math.max(due,a),Math.min(actual,b));
  }
  const remainder = post-observed-(late-overlap);
  requireThat(remainder >= 0);
  let service = null;
  if (native !== null) {
    // Host timestamps have their own origin. Never place them on the page
    // timeline, nor subtract a concurrent prefetch from queue residence.
    exact(native,['id','ticks']);
    requireThat(Array.isArray(native.id) && native.id.length === id.length &&
      id.every((n,i) => n === native.id[i]));
    const a = native.ticks;
    requireThat(Array.isArray(a) && a.length === host.length);
    ordered(a);
    requireThat(a.at(-1)-a[0] <= t.receive-t.send);
    service = a.slice(1).map((v,i) => v-a[i]);
  }
  return {post,slices,late,overlap,remainder,service};
}
