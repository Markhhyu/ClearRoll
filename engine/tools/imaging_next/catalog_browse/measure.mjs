// Serialized into the owned WebView. No full-list reads between input and last frame.
export function observe({ expected, arm, rapid, diagnostic }) {
  const probe = window.__crBrowse;
  probe.arm = arm;
  probe.clear();
  const select = document.querySelector('[data-testid=library-flag-filter]');
  const grid = document.querySelector('[data-testid=library-grid]');
  const input = [], frames = [], tasks = [], valid = [], calls = [];
  const count = rapid ? 3 : 1;
  let running = true, first;
  const perf = new PerformanceObserver(list => {
    for (const task of list.getEntries()) tasks.push([task.startTime, task.duration]);
  });
  const longTasks = PerformanceObserver.supportedEntryTypes.includes('longtask');
  if (longTasks) perf.observe({ type:'longtask' });
  // Count native calls in every run, inspect full replies only in diagnostics.
  window.__studyIpc = {n:0, detail:diagnostic ? calls : null};
  const onChange = () => input.push({ t:performance.now(), flag:select.value });
  select.addEventListener('change', onChange, true);
  function correctFrame() {
    if (document.visibilityState !== 'visible' || select.value !== 'pick' || grid.scrollTop !== 0 ||
        document.querySelector('[role=dialog]')) return 0;
    const rect = grid.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1 || rect.top >= innerHeight) return 0;
    let seen = 0;
    for (const cell of grid.querySelectorAll('.library-cell')) {
      const b = cell.getBoundingClientRect();
      if (b.top >= Math.min(innerHeight, rect.bottom)) break;
      if (b.bottom <= rect.top || b.width < 1 || b.height < 1 || b.right <= rect.left || b.left >= rect.right) continue;
      const img = cell.querySelector('img');
      if (+cell.dataset.index !== seen || cell.dataset.path !== expected[seen] ||
          !img?.complete || !img.naturalWidth || !img.naturalHeight) return 0;
      seen++;
    }
    return seen;
  }
  function frame() {
    if (!running) return;
    const now = performance.now();
    frames.push(now);
    if (input.length === count) {
      const seen = correctFrame();
      const prev = valid.at(-1);
      valid.push({ t:performance.now(), seen, index:frames.length });
      if (seen && prev?.seen === seen) first ??= valid.at(-1);
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
  window.__measure = async () => {
    const start = input.at(-1).t;
    const deadline = start + 90000;
    let last, stable, drained;
    while (performance.now() < deadline) {
      await new Promise(requestAnimationFrame);
      if (valid.length < 2) continue;
      const [a,b] = valid.slice(-2);
      if (!a.seen || a.seen !== b.seen || b.index !== a.index + 1) continue;
      if (probe.inFlight.refresh || probe.inFlight.query) continue;
      const events = probe.events;
      const refresh = events.findLast(e => e.type === 'refresh' && e.eligible && e.t >= start);
      if (!refresh) continue;
      drained = events.findLast(e => e.type === 'settled' && e.t >= refresh.t && !e.query && !e.refresh);
      last = events.findLast(e => e.type === 'react-commit' && e.t >= start);
      const applied = events.find(e => e.gen === refresh.gen && e.type === 'applied');
      // A synchronous store listener may commit before the caller logs 'applied'.
      const recomputed = events.findLast(e => e.type === 'recompute' &&
        e.mode === (arm === 'A' ? 'native' : 'memory') && e.t >= start);
      if (!drained || !last || !applied || !recomputed || last.seq <= recomputed.seq ||
          last.first !== expected[0] || a.t < last.t) continue;
      // Recover the first confirmed frame following the final commit, even if
      // observing settlement happened later. Never add idle padding to B.
      stable = valid.find((v,i) => i && v.seen && v.seen === valid[i-1].seen && valid[i-1].t >= last.t);
      if (stable) break;
    }
    running = false;
    select.removeEventListener('change', onChange, true);
    await new Promise(r => setTimeout(r, 60));
    perf.disconnect();
    if (!stable) throw new Error('No verified final frame: ' + JSON.stringify({
      input, first, last, drained, tail:probe.events.slice(-5), state:probe.state,
      sample:valid.slice(-3), visibility:document.visibilityState,
      paths:[...grid.querySelectorAll('.library-cell')].slice(0,3).map(c=>c.dataset.path),
    }));
    const end = Math.max(stable.t, drained.t);
    const intervals = frames.slice(1).flatMap((t,i) => t >= start && frames[i] < end ? [t-frames[i]] : []);
    return {
      input, events:probe.events, calls, ipcCount:window.__studyIpc.n, first, stable, drained,
      elapsed:{ firstScreenMs:first.t-start, listStableMs:stable.t-start, backgroundDrainMs:drained.t-start },
      frameGaps:intervals, long:longTasks ? tasks.filter(([t,d]) => t < end && t+d > start) : null,
      viewport:[innerWidth, innerHeight, devicePixelRatio, grid.clientWidth, grid.clientHeight],
      state:probe.state,
    };
  };
}
