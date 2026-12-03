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

  it('budgets measured adapter/host baselines and limits both native dimensions and policy', () => {
    const items = [small, small, small, small];
    expect(admitRenderLanes(4, items, measured, policy)).toMatchObject({ lanes: 3, basis: 'measured' });
    expect(admitRenderLanes(4, items, measured, { ...policy, gpuBudgetGiB: 2 })).toMatchObject({ lanes: 1, basis: 'measured' });
    expect(admitRenderLanes(4, items, { ...measured, system_commit_available_bytes: 3 * GIB }, policy)).toMatchObject({ lanes: 1, basis: 'measured' });
    // Device allocations can also consume Windows commit. Reserving only
    // the host's CPU buffers would incorrectly admit two lanes here.
    expect(admitRenderLanes(4, items, { ...measured, system_commit_available_bytes: 5 * GIB }, policy)).toMatchObject({ lanes: 1, basis: 'measured' });
    expect(admitRenderLanes(4, [...items, { width: 7000, height: 4700 }], measured, policy)).toMatchObject({ lanes: 1, basis: 'measured' });
  });
});
