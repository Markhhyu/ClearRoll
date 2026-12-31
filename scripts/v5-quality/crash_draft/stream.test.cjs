const test = require('node:test');
const assert = require('node:assert/strict');
const { install } = require('./stream.cjs');

function mock(policy = 'merge') {
    const calls = [];
    global.window = { __TAURI_INTERNALS__: {
        invoke: (name, { arg }) => new Promise((resolve, reject) => calls.push({ arg, resolve, reject }))
    } };
    install({ image: 'test', policy, ack: 1 });
    const s = window.__draftStudy;
    const edit = (seq, owner = 2, token = 42, conflict = false) =>
        s.push({ seq, body: { _spkRevision: token, geometry: 2, exposure: seq / 8 } }, owner, conflict);
    return { calls, s, edit };
}

for (const policy of ['each', 'merge']) {
    test(policy + ' keeps the first in flight and binds receipts to sent generations', async () => {
        const { calls, s, edit } = mock(policy);
        edit(2);
        edit(3);
        edit(4);
        assert.equal(calls.length, 1);
        assert.equal(calls[0].arg.body.exposure, .25);
        assert.equal(s.peak, policy === 'merge' ? 2 : 3);
        const wanted = policy === 'merge' ? [2, 4] : [2, 3, 4];
        for (const [i, seq] of wanted.entries()) {
            assert.equal(calls[i].arg.seq, seq);
            assert.equal(s.ack, i ? wanted[i - 1] : 1);
            calls[i].resolve(seq);
            await Promise.resolve();
        }
        await s.tail;
        assert.equal(s.ack, 4);
        assert.equal(s.depth, 0);
        assert.equal(s.failed, false);
    });
}

for (const error of ['owner', 'revision', 'conflict', 'duplicate', 'receipt', 'write']) {
    test('stop on ' + error + ' without crediting or publishing pending work', async () => {
        const { calls, s, edit } = mock();
        edit(2);
        edit(3);
        if (error === 'owner') edit(4, 3);
        if (error === 'revision') edit(4, 2, 41);
        if (error === 'conflict') edit(4, 2, 42, true);
        if (error === 'duplicate') edit(3);
        if (error === 'write') calls[0].reject(Error('disk'));
        else calls[0].resolve(error === 'receipt' ? 3 : 2);
        await s.tail;
        edit(5);
        assert(s.failed && s.ack < 3);
        assert.equal(calls.length, 1);
        assert(!s.events.some(([name]) => name === 'replaced'));
    });
}
