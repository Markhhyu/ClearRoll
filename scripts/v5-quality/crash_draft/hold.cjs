// Same Release binary for both arms. A valid, mounted exposure gesture
// enters begin only after the track has accepted a primary press.
function install(policy) {
    if (!['plain','hold'].includes(policy) || typeof window.__w19Pause !== 'function')
        throw Error('missing W19 mount or arm');
    const g = window.__temporaryGesture;
    const begin = g.begin;
    let release, generation, done;
    const mark = window.__gapMark;
    window.__gapMark = (tag,a,b) => {
        mark(tag,a,b);
        if (tag === 'releaseOwner') {
            generation = undefined;
            done = false;
        }
        if (tag === 'requestOn') generation = a;
        if (tag === 'fullOff' && generation === a) done = true;
    };
    g.begin = function(...args) {
        const result = begin.apply(this,args);
        const e = window.event;
        if (release || e?.type !== 'pointerdown' || !e.isPrimary || e.button !== 0) throw Error('invalid begin');
        if (policy === 'hold') release = window.__w19Pause();
        window.__gapMark('downHold', Number(policy === 'hold'),Number(!!release));
        return result;
    };
    for (const name of ['finish','abandon']) {
        const fn = g[name];
        g[name] = function(...args) {
            const restore = release;
            release = undefined;
            try { return fn.apply(this,args); }
            finally {
                // Let the synchronous commit replace the old generation first.
                // Cancellation and unchanged values may still need the old job.
                if (restore) queueMicrotask(restore);
            }
        };
    }
    window.__w19.waitFull = async () => {
        // After drain only. Do not hold the next pointer until a frame arrives.
        const start = performance.now();
        while (!done && performance.now()-start < 5000) await new Promise(r=>setTimeout(r,16));
        if (!done || release) throw Error('missing full retirement');
        await new Promise(r=>setTimeout(r,100));
    };
}
module.exports = {install};
