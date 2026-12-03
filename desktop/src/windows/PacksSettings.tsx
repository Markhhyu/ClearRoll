// PacksSettings.tsx — the installed L1 content packs and the install door.

import { useEffect, useState } from 'react';
import { platform } from '../platform';
import { packPort, type InstalledPack } from '../ports/packs';
import { tz } from '../i18n';

export function PacksSettings() {
  const [packs, setPacks] = useState<InstalledPack[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const refresh = async () => {
    try {
      setPacks((await packPort().list()).packs);
      setError('');
    } catch (e) {
      setPacks([]);
      setError(String(e));
    }
  };

  useEffect(() => { void refresh(); }, []);

  const action = async (fn: () => Promise<void>) => {
    setBusy(true); setError(''); setNotice('');
    try { await fn(); } catch (e) { setError(String(e)); } finally { setBusy(false); }
  };

  const install = () => void action(async () => {
    const [path] = await platform().pickFiles(tz('Install content pack', '安装内容包'));
    if (!path) return;
    const result = await packPort().install(path);
    setNotice(`${result.name} ${result.version}`);
    await refresh();
  });

  const remove = (id: string) => void action(async () => {
    await packPort().uninstall(id);
    await refresh();
  });

  return (
    <div className="settings-group">
      <h3>{tz('Content packs', '内容包')}</h3>
      <p className="caption">{tz(
        'Packs add film and paper profiles, LUTs, presets, borders and watermark templates. v1 packs are data only: they never run code. Every installed pack carries its provenance badge.',
        '内容包可添加胶片/相纸配置、LUT、预设、边框和水印模板。v1 的内容包只含数据，不执行代码；每个已安装的包都会显示来源徽章。',
      )}</p>
      <div style={{ display: 'flex', gap: 'calc(8px * var(--ui-scale))', alignItems: 'center' }}>
        <button className="btn" disabled={busy} onClick={install}>{tz('Install pack…', '安装内容包…')}</button>
        {notice && <span className="caption">{notice}</span>}
      </div>
      {error && <p className="caption" role="alert">{error}</p>}
      {packs === null ? (
        <p className="caption">{tz('Loading packs…', '正在读取内容包…')}</p>
      ) : packs.length === 0 ? (
        <p className="caption">{tz('No packs installed.', '尚未安装内容包。')}</p>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'calc(6px * var(--ui-scale))' }}>
          {packs.map((pack) => (
            <div key={pack.id} style={{ display: 'flex', alignItems: 'baseline', gap: 'calc(8px * var(--ui-scale))' }}>
              <span style={{ flex: 1 }}>
                {pack.name ?? pack.id}
                <span className="caption"> {pack.version} · {pack.kind ?? '?'} · {pack.provenance ?? '?'}</span>
              </span>
              <button className="btn" disabled={busy} onClick={() => remove(pack.id)}>{tz('Remove', '移除')}</button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}