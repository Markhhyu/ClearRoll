// Append only to the disposable desktop's session-crop.test.ts fixture.
// Same real save queue and selection lifecycle, injected host and storage.
describe('W20 departure with a finished adjustment',()=>{
  afterEach(()=>vi.unstubAllGlobals());
  for (const conflict of [false,true]) {
    it('rejects B and keeps X after save failure, conflict='+conflict,async()=>{
      vi.stubGlobal('__w20',{fence:true});
      const abandon=vi.fn(async()=>{});
      vi.stubGlobal('__temporaryGesture',{abandon});
      const {renderScheduler}=await import('./renderScheduler');
      session.setAdjustments(x=>({...x,exposure:.6875}));
      const pending=vi.fn();
      renderScheduler.scheduleFull(pending);
      fake.save.mockRejectedValueOnce(new Error(conflict?'EXTERNAL_EDIT_CONFLICT':'disk full'));
      await session.select(b);
      expect(abandon).toHaveBeenCalledOnce();
      expect(state().selection).toBe(a);
      expect(state().engineSession).toBe('s1');
      expect(state().sidecar.adjustments.exposure).toBe(.6875);
      expect(session.hasPendingEdits()).toBe(true);
      expect(!!state().externalEditConflict).toBe(conflict);
      expect(fake.load).not.toHaveBeenCalled();
      expect(await session.flushSave()).toBe(!conflict);
      expect(fake.save.mock.calls.map(([path])=>path)).toEqual(conflict?[a]:[a,a]);
      for (const doc of docs()) expect(decodeSidecar(doc).adjustments.exposure).toBe(.6875);
      await pause();
      if (conflict) expect(pending).not.toHaveBeenCalled();
    });
  }

  it('rejects late A full job after a B render error beyond selection commit',async()=>{
    vi.stubGlobal('__w20',{fence:true});
    const {renderScheduler}=await import('./renderScheduler');
    const stale=vi.fn();
    renderScheduler.scheduleFull(stale);
    fake.render.mockRejectedValue(new Error('render failed'));
    await session.select(b);
    await pause();
    expect(state().selection).toBe(b);
    expect(state().engineSession).not.toBe('s1');
    expect(fake.render).toHaveBeenCalled();
    expect(state().lastError).toBeTruthy();
    expect(stale).not.toHaveBeenCalled();
  });
});
