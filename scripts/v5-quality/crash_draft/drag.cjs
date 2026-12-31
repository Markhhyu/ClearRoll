// W19. The original decision recorder filters pointerup after finish().
// Observe capture and dispatch independently, including the actual button-up.
function observe({track, policy}) {
    const rail = document.querySelector(track), events = [];
    const put = (name, ...args) => events.push([name,performance.now(),...args]);
    const snap = () => window.__decisions.snapshot().moves.at(-1)?.samples.length ?? 0;
    let id, turn = 0, current;
    const names = ['pointerdown','gotpointercapture','pointermove','pointercancel',
        'lostpointercapture','pointerup'];
    for (const name of names) window.addEventListener(name,e => {
        if (name === 'pointermove' && !e.buttons) return;
        if (name === 'pointerdown') { turn++; id = e.pointerId; }
        current = e;
        put(name,turn,e.pointerId,e.buttons,e.isTrusted,rail.contains(e.target),
            rail.hasPointerCapture(e.pointerId),document.hasFocus(),e.timeStamp);
    },true);
    for (const name of ['focus','blur']) window.addEventListener(name,e => {
        if (e.target === window) put(name,turn,e.isTrusted);
    });
    document.addEventListener('visibilitychange',()=>put('visible',turn,!document.hidden));
    const g = window.__temporaryGesture;
    for (const key of ['begin','finish','abandon']) {
        const f = g[key];
        g[key] = function(...args) {
            const e = window.event;
            put(key,turn,key === 'begin' ? 0 : snap(),e?.type ?? '',e === current,
                key === 'abandon' ? args[0] : '',rail.hasPointerCapture(id));
            return f.apply(this,args);
        };
    }
    window.__w19 = {
        events, policy,
        drop() {
            if (turn !== 1 || !rail.hasPointerCapture(id) || snap() !== 9) throw Error('wrong release point');
            put('drop',turn,id);
            rail.releasePointerCapture(id);
        }
    };
}
module.exports = {observe};
