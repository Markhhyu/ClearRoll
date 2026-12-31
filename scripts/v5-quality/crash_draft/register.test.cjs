const test = require('node:test');
const assert = require('node:assert/strict');
const {install} = require('./gap.cjs');

function record(...events) {
    let count = 0;
    global.window = {__refresh:{
        undo(){}, encoded(){}, registered(){ count++; }
    }};
    global.PerformanceObserver = class { observe(){} disconnect(){} takeRecords(){return [];} };
    try {
        install('full');
        for (const event of events) window.__gapMark(...event);
        window.__refresh.registered();
        window.__refresh.encoded(null,null,null,.1);
        const last = window.__gapResult().events.at(-1);
        return [count,last[0],last[2]];
    } finally {
        delete global.window;
        delete global.PerformanceObserver;
    }
}
test('both the legacy and entry-aware probe preserve the original callback',()=>{
    const release = ['register',9];
    assert.deepEqual(record(release),[1,'linear',9]);
    assert.deepEqual(record(release,['active',71,9]),[1,'linear',9]);
});
test('never borrow a registration from another generation or across an intervening event',()=>{
    assert.throws(()=>record(['active',71,9]),/registration not traced/);
    assert.throws(()=>record(['register',9],['active',71,10]),/registration not traced/);
    assert.throws(()=>record(['register',9],['dispose',70,70],['active',71,9]),/registration not traced/);
});
