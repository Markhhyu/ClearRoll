import { expect, it } from 'vitest';
import { progressPercent, trackBatch, type ExportProgress } from './batchProgress';

it('combines concurrent jobs once, even with retries and out-of-order completion', () => {
  let view!: ExportProgress;
  const tracker = trackBatch(4, p => { view = p; });
  const send = (id: string, fraction: number, stage = 'render') =>
    tracker.event({ event: 'progress', progress_id: id, stage, fraction });
  tracker.start(0, 'slow', 'a');
  tracker.start(1, 'fast', 'b');
  send('a', 0.5, 'retouch_smart');
  send('b', 0.75);
  expect(progressPercent(view)).toBe(25);
  tracker.settle(1, false);
  expect(view.done).toBe(1);
  expect(view.current?.name).toBe('slow');
  tracker.start(1, 'retry', 'first');
  tracker.start(1, 'retry', 'second');
  send('first', 1, 'done');
  send('b', 1, 'done');
  expect(progressPercent(view)).toBe(31);
  tracker.settle(1, false);
  tracker.settle(1, false); // A skip before any host request.
  send('a', 1, 'done');
  expect(progressPercent(view)).toBeLessThan(100);
  tracker.settle(0, false);
  tracker.finish(false);
  expect(progressPercent(view)).toBe(100);
  expect(view.done).toBe(4);
});

it('drops cancelled and late work without forgetting finished frames', () => {
  let view!: ExportProgress;
  const tracker = trackBatch(20, p => { view = p; });
  tracker.start(0, 'one', '1');
  tracker.start(1, 'two', '2');
  tracker.settle(0, true);
  tracker.settle(1, false);
  tracker.finish(true);
  tracker.event({ event: 'progress', progress_id: '1', fraction: 1, stage: 'done' });
  expect(view).toMatchObject({ done: 1, total: 20, stopped: true, running: 0 });
  expect(progressPercent(view)).toBe(5);
});
