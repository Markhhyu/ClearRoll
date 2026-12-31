"""W21. Adapt the pinned W20 driver only inside each new RAW trial."""
from pathlib import Path
import shutil


def scripts():
    # Reuse W20's held save, input capture, actual SQLite discard and full
    # two-document cold check. Do not change the W20 replay sources.
    for name,changes in {
        "gesture.cjs": [
            # Keep setup history independent of crossing the 500 ms undo
            # boundary during RAW initialization. The measured rail is untouched.
            ("        b.setGeometry({ quarterTurns: 2 });",
             "        b.beginGesture();\n        b.setGeometry({ quarterTurns: 2 });"),
            ("        b.setAdjustments({ exposure: initial });",
             "        b.beginGesture();\n        b.setAdjustments({ exposure: initial });"),
            ("await sleep(1100);","await sleep(3500);"),
            ("        preview(ev) {","        withoutFrame() { event('waiting',samples.length); },\n        preview(ev) {"),
            ("join(__dirname,'other.png')","join(__dirname,'other.arw')"),
            ("assert(image.endsWith('.png'));","assert(image.endsWith('.arw'));")],
        "switch.cjs": [
            ("""        const start = performance.now();
        while (!window.__w20.events.some(e=>e[0]==='active') ||
               !window.__CLEARROLL_TEST__.linearViewportState().linearPreview) {
            if (performance.now()-start>350) throw Error('no viewport before deadline');
            await new Promise(r=>setTimeout(r,4));
        }""","""        if (!window.__w20.events.some(e=>e[0]==='queued')) throw Error('no timer');
        await new Promise(resolve=>setTimeout(resolve,220));"""),
            ("const [policy,route]", "const follow = require('./follow.cjs');\nconst [policy,route]"),
            ("const {initial,parent,drag} = metrics;",
             "const {initial,parent,drag} = metrics;\n    await follow.observe(ctx);"),
            ("await new Promise(resolve => setTimeout(resolve,550));","// Real discard, no injected delay."),
            ("await send(other => {", "await send(({other,route,image}) => {"),
            ("""    },other);
    await has('cancel');
    if (route==='back') await back();""",
             """        if (route==='back') queueMicrotask(()=>{
            window.__gapMark('back');
            window.__back = window.__CLEARROLL_TEST__.selectFrame(image);
        });
    },{other,route,image});
    await has('cancel');"""),
            ("    await sleep(1200);", """    assert.deepEqual(await shape(),state);
    assert.deepEqual((await snapshot()).raw,a);
    assert(await send(()=>window.__sameHistory()));
    metrics.follow = await follow.after(ctx,metrics);
    const z = metrics.follow.final;
    a.adjustments.exposure = state[0] = z;"""),
            ("if (!targetB) assert(metrics.switch.end.same);","assert.equal(metrics.switch.end.same,z===initial);"),
            ("assert.deepEqual(await shape(),[initial,2,false]);","assert.deepEqual(await shape(),[z,2,false]);"),
            ("mark('cold',{a:initial","mark('cold',{a:z"),
            ("switched:true,live:[initial]","switched:true,live:[z]")],
    }.items():
        text = Path(__file__).with_name(name).read_text(encoding="utf8")
        for old,new in changes:
            assert text.count(old)==1,old
            text = text.replace(old,new)
        yield name,text


def install(home, mode):
    assert __debug__ and home.name.startswith("raw-temp_switch-")
    assert not (home/"other.arw").exists()
    assert (home/"target.arw").is_file()
    for name,text in scripts():
        dest = home/name
        assert not dest.is_symlink() and dest.read_bytes()==Path(__file__).with_name(name).read_bytes()
        dest.write_text(text,encoding="utf8")
    shutil.copyfile(Path(__file__).with_name("follow.cjs"),home/"follow.cjs")
    (home/"return-mode").write_text(mode,encoding="ascii")
