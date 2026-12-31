// W18: only the synthetic chart. Move delivery, never alter the frame,
// generation, renderer, eligibility, scheduler or release decision.
function install(arm) {
    if (!['early','late','retry'].includes(arm)) throw Error('unknown chart condition');
    const mark = window.__gapMark, fetch = window.fetch.bind(window);
    let active = false, full = false, held = false, start, next, serial = 0;
    const undo = window.__refresh.undo;
    window.__refresh.undo = () => {
        active = true;
        undo();
    };
    window.__gapMark = (name,...args) => {
        mark(name,...args);
        if (!active) return;
        if (name === 'releaseOwner') active = false;
        if (name === 'fullOn') full = true;
        if (name === 'fullOff') full = false;
        if (name === 'return:render_view' && start == null) start = performance.now();
        if (name === 'fetch:render_linear_print' && start != null) {
            const number = ++serial;
            const ms = number === 1 ? (arm === 'early' ? 300 : 440) : (arm === 'retry' ? 0 : 420);
            next = {name:'linearGate',number,ms,until:(number === 1 ? start : performance.now())+ms};
        }
        if (name === 'fetch:render_view' && full && !held && serial === 1) {
            held = true;
            next = {name:'fullGate',number:1,ms:180,until:performance.now()+180};
        }
    };
    window.fetch = async (...args) => {
        const gate = next;
        next = undefined;
        const reply = await fetch(...args);
        if (gate) {
            mark(gate.name,gate.number,gate.ms);
            const remaining = gate.until-performance.now();
            if (remaining > 0) await new Promise(done => setTimeout(done,Math.ceil(remaining)));
        }
        return reply;
    };
}
module.exports = {install};
