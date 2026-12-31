// W14. In-page taps run only in the mounted, disposable desktop.
// Copy a small rectangle from the *canvas target*, after its render pass,
// in the same command encoder. Never block pointer processing on readback.
function installRefresh({ arm, test }) {
    const now = () => performance.now();
    const store = window.__spk.sessionStore;
    const data = { arm, test, draws: [], timing: [], repairs: [] };
    const reads = [];
    const eager = arm === 'eager';
    let preparing = false, reference = false, capture = false, guard, token, paused = false;
    const diagnostics = test === 'pixels';
    window.__refresh = {
        begin() {
            const s = store.getState();
            const {selection,engineSession,sidecar,undo,redo} = s;
            guard = (before) => {
                const t = store.getState();
                return !!selection && !!engineSession && selection === t.selection && engineSession === t.engineSession &&
                    sidecar === t.sidecar && !t.externalEditConflict && !t.pair && !t.batchExporting && !t.redecoding &&
                    (!before || (undo === t.undo && redo === t.redo));
            };
        },
        armRelease() {
            if (test === 'zoom' && capture) {
                const {fit,zoom} = store.getState().view;
                data.releaseView = [fit,zoom];
            }
            preparing = false;
            if (!eager) return false;
            if (token || !guard(true)) throw Error('release owner changed');
            const check = guard;
            token = () => {
                if (!check(false)) throw Error('release no longer current');
                data.repairs.push(now());
                return true;
            };
            return true;
        },
        takeRelease() {
            const check = token;
            token = undefined;
            return check;
        },
        undo() {
            data.undo = now();
            preparing = capture = true;
        },
        delay() {
            const ms = preparing && eager ? 0 : 450;
            data.timing.push(['delay', now(), ms]);
            return ms;
        },
        registered() { data.timing.push(['ready', now()]); },
        encoded(device, encoder, target, exposure) {
            if (!capture || paused) return;
            data.adapter ??= device.adapterInfo?.vendor || 'unknown';
            const item = { t: now(), exposure: exposure ?? null, reference };
            data.draws.push(item);
            if (!diagnostics) return;
            const {width,height,format} = target;
            const columns = format === 'rgba16float' ? 32 : 64;
            if (!['bgra8unorm','rgba8unorm','rgb10a2unorm','rgba16float'].includes(format) || width < columns || height < 8)
                throw Error('unsupported canvas target '+format);
            item.view = [width,height,format];
            const buffer = device.createBuffer({size:2048,usage:GPUBufferUsage.COPY_DST | GPUBufferUsage.MAP_READ});
            encoder.copyTextureToBuffer({texture:target,origin:[Math.floor(width/2)-columns/2,Math.floor(height/2)-4]},
                {buffer,bytesPerRow:256}, [columns,8]);
            reads.push(Promise.resolve().then(async () => {
                try {
                    await buffer.mapAsync(GPUMapMode.READ);
                    item.pixels = btoa(String.fromCharCode(...new Uint8Array(buffer.getMappedRange())));
                    buffer.unmap();
                } catch { item.failed = true; }
                finally { buffer.destroy(); }
            }));
        },
        async result() {
            if (diagnostics) {
                // After settling, replay the exact unrounded values against a
                // fresh, current print. Do not reuse an earlier frame as oracle.
                const move = window.__decisions.snapshot().moves[1];
                reference = true;
                for (const ev of [.6875, ...move.samples.map(s => s[1])]) {
                    if (!window.__referenceDraw(ev)) throw Error('reference no longer current');
                }
                paused = true;
                await Promise.all(reads);
            }
            if (token || data.draws.some(row => row.failed)) throw Error('incomplete capture');
            return data;
        }
    };
}
module.exports = { installRefresh };
