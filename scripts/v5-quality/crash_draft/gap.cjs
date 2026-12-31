// One isolated desktop. Keep all WebView timestamps on the performance clock.
function install(policy) {
    if (!['full','reuse'].includes(policy)) throw Error('unknown gap policy');
    const events = [], tasks = [];
    const mark = (name, value, size) => {
        if (name.includes(':') && !/:(render_linear_print|prepare_linear_view|render_view)$/.test(name)) return;
        events.push([name,performance.now(),Number.isSafeInteger(value) ? value : null,size ?? null]);
    };
    window.__gapMark = mark;
    const record = rows => {
        for (const e of rows) tasks.push([e.startTime,e.duration]);
    };
    const observer = new PerformanceObserver(list => record(list.getEntries()));
    observer.observe({type:'longtask'});
    const refresh = window.__refresh;
    const undo = refresh.undo;
    refresh.undo = () => {
        window.__gapPolicy = policy;
        undo();
    };
    const original = refresh.encoded;
    let generation;
    const register = refresh.registered;
    refresh.registered = () => {
        // W18 also records the entry assigned inside registerLinearViewport.
        // Require adjacency and the same generation, never scan past a gap.
        const last = events.at(-1);
        const entry = last?.[0] === 'active' ? last : undefined;
        const prior = entry ? events.at(-2) : last;
        if (prior?.[0] !== 'register' || (entry && entry[3] !== prior[2]))
            throw Error('registration not traced');
        generation = prior[2];
        register();
    };
    refresh.encoded = (device,enc,target,ev) => {
        mark(ev == null ? 'normal' : 'linear',generation);
        original(device,enc,target,ev);
    };
    window.__gapResult = () => {
        record(observer.takeRecords());
        observer.disconnect();
        return {policy,events,tasks,at:performance.now()};
    };
    return performance.now();
}
module.exports = { install };
