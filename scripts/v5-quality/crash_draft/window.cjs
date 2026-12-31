// W17. During the comparison, only the test desktop's own WebView child
// receives messages. Keep setup, timer, input path and drain identical.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {join} = require('node:path');

async function drag({xs,y,mode,pid,br,send,sleep,chromium,port}) {
    assert(['attached','detached'].includes(mode) && br.isConnected());
    const disconnect = mode === 'detached';
    const start = performance.now();
    const view = await send(() => {
        const log = window.__w17 = {errors:0,focus:[document.hasFocus()]};
        for (const event of ['error','unhandledrejection'])
            addEventListener(event, () => log.errors++);
        setTimeout(() => {
            log.focus.push(document.hasFocus());
            window.__decisions.undo();
        },200);
        addEventListener('pointerup', () => {
            log.focus.push(document.hasFocus());
            setTimeout(async () => {
                await window.__decisions.drain();
                log.drained = performance.now();
            },0);
        }, {once:true,capture:true});
        return [innerWidth,innerHeight,devicePixelRatio];
    });
    if (disconnect) await br.close();
    const begin = performance.now();
    assert.equal(br.isConnected(),!disconnect);
    assert(begin-start < 170);
    const worker = spawn('python',['-B',join(__dirname,'window_drag.py')],{windowsHide:true});
    const done = new Promise((resolve,reject) => {
        let output = '';
        worker.on('error',reject);
        worker.stdout.on('data',chunk => output+=chunk);
        worker.stderr.pipe(process.stderr);
        worker.on('close',code => code ? reject(Error('window drag '+code)) : resolve(output));
    });
    const pause = 465-(performance.now()-start);
    await sleep(pause);
    worker.stdin.end(JSON.stringify({pid,xs,y,view}));
    const calls = JSON.parse(await done);
    await sleep(250);
    const end = performance.now();
    assert.equal(br.isConnected(),!disconnect);
    if (disconnect)
        br = await chromium.connectOverCDP('http://127.0.0.1:'+port,{timeout:3000});
    const pages = br.contexts()[0].pages();
    assert.equal(pages.length,1);
    const page = pages[0];
    const status = await page.evaluate(() => window.__w17);
    assert(status?.drained && !status.errors);
    return {br,page,record:{mode,begin,end,calls,status,view,xs,y}};
}

module.exports = { drag };
