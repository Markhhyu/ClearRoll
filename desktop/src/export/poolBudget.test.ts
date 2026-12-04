import { describe, expect, it } from 'vitest';
import { admitRenderLanes, GIB } from './poolBudget';

const policy = { gpuBudgetGiB: 4, hostBudgetGiB: 6 };
const small = { width: 4000, height: 2500 };
const device = { total_bytes: GIB / 4, device_heap_capacity_bytes: 8 * GIB };
const measured = { ...device, process_rss_bytes: GIB / 2, system_physical_available_bytes: 8 * GIB, system_commit_available_bytes: 16 * GIB };

describe('render pool budget', () => {
  it('uses only the interactive lane without the adapter or with unknown frame dimensions', () => {
    expect(admitRenderLanes(4, [small, small], { total_bytes: 0 }, policy)).toMatchObject({ lanes: 1, basis: 'unavailable' });
    expect(admitRenderLanes(4, [small, null], measured, policy)).toMatchObject({ lanes: 1, basis: 'unavailable' });
  });

  it('limits estimated admission if process RSS is not reported', () => {
    const estimate = { ...device, system_physical_available_bytes: 12 * GIB };
    expect(admitRenderLanes(4, [small, small, small, small], estimate, policy)).toMatchObject({ lanes: 2, basis: 'estimated' });
  });

  it('admits multi-lane CPU pipelining on one shared GPU and enforces host/commit ceilings', () => {
    const items = [small, small, small, small];
    // 4 lanes requested on 6 GiB host headroom admits 4 logical lanes on 1 GPU.
    expect(admitRenderLanes(4, items, measured, policy)).toMatchObject({ lanes: 4, basis: 'measured' });
    // GPU headroom must still fit 1x GPU frame allocation.
    expect(admitRenderLanes(4, items, measured, { ...policy, gpuBudgetGiB: 1 })).toMatchObject({ lanes: 1, basis: 'measured' });
    // 33 MP frames (~3.25 GiB GPU + ~1.75 GiB Host) still fit 3 pipelined lanes on 1 shared GPU.
    expect(admitRenderLanes(4, [...items, { width: 7000, height: 4700 }], {
      ...measured, device_heap_capacity_bytes: 16 * GIB, system_physical_available_bytes: 12 * GIB, system_commit_available_bytes: 16 * GIB,
    }, { gpuBudgetGiB: 8, hostBudgetGiB: 6 })).toMatchObject({ lanes: 3, basis: 'measured' });
    // Windows system commit still bounds (1x GPU + N x Host).
    expect(admitRenderLanes(4, items, { ...measured, system_commit_available_bytes: 4 * GIB }, policy)).toMatchObject({ lanes: 1, basis: 'measured' });
    expect(admitRenderLanes(4, items, { ...measured, system_commit_available_bytes: 6 * GIB }, policy)).toMatchObject({ lanes: 2, basis: 'measured' });
  });
});
