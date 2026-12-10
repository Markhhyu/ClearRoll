import type { ReactNode } from 'react';
import { tz } from '../i18n';
import type { InstalledPack, RepositoryPack } from '../ports/packs';

type PackInfo = Pick<InstalledPack, 'id' | 'name' | 'kind' | 'license' | 'provenance'>
  & Partial<Pick<InstalledPack, 'modelTask' | 'modelBackend' | 'description'>>;

// The signed repository index has no model task field. Installed descriptors take precedence.
const repositoryModelTasks = new Map([
  ['app.clearroll.model.big-lama-fp16', 'inpaint-fast'],
  ['app.clearroll.model.birefnet-lite', 'subject-segmentation'],
  ['app.spektralab.model.isnet-general-use', 'subject-segmentation'],
  ['app.clearroll.model.sd15-inpaint-q8', 'inpaint-smart'],
  ['app.clearroll.model.smart-inpaint-q4', 'inpaint-smart'],
]);

function packPurpose(pack: PackInfo) {
  const task = pack.kind === 'model' ? pack.modelTask ?? repositoryModelTasks.get(pack.id) : undefined;
  switch (task) {
    case 'inpaint-fast': return {
      title: tz('Fast removal', '快速移除'),
      description: tz('Fills brushed areas after removing small distractions such as wires, dust, or small objects.',
        '用于快速擦除电线、灰尘和小物体，并填补涂抹区域。'),
    };
    case 'subject-segmentation': return {
      title: tz('AI subject masks', 'AI 主体分割'),
      description: tz('Creates a subject mask to separate a person or object from the background.',
        '创建主体蒙版，自动分离人物或物体与背景。'),
    };
    case 'inpaint-smart': return {
      title: tz('Smart removal', '智能移除'),
      description: tz('Generatively fills the space left by people or large objects in complex backgrounds.',
        '用于移除路人或大物体，并生成补全复杂背景。'),
    };
  }
  return { title: null, description: pack.description?.trim() || kindPurpose(pack.kind) };
}

function kindPurpose(kind: string | null) {
  switch (kind) {
    case 'profile': return tz('Adds film or paper profiles to the editor.', '为编辑器添加胶片或相纸配置。');
    case 'preset': return tz('Adds a preset for editing or export.', '添加编辑或导出预设。');
    case 'border': return tz('Adds a paper border style for photos.', '添加照片可用的相纸边框样式。');
    case 'watermark-template': return tz('Adds a watermark template to the export panel.', '为导出面板添加水印模板。');
    case 'lut': return tz('A color lookup table that can be installed and listed in this version.', '色彩查找表，当前版本可安装和查看。');
    case 'model': return tz('Adds an AI model to the editor.', '为编辑器添加 AI 模型。');
    default: return null;
  }
}

function provenanceLabel(value: string) {
  switch (value) {
    case 'measured': return tz('Measured', '实测');
    case 'estimated': return tz('Estimated', '估算');
    case 'community': return tz('Community', '社区');
    case 'unsourced': return tz('Unspecified source', '未注明来源');
    default: return value;
  }
}

function PackCard({ pack, version, extra, state, action, management, children }: {
  pack: PackInfo;
  version: string;
  extra?: string;
  state?: string;
  action?: ReactNode;
  management?: boolean;
  children?: ReactNode;
}) {
  const name = pack.name?.trim() || pack.id;
  const purpose = packPurpose(pack);
  const metadata = [purpose.title && name, `v${version}`, extra].filter(Boolean).join(' · ');
  return (
    <article className="pack-card" aria-label={name} data-testid="pack-card">
      <div className="pack-card-header">
        <h4>{purpose.title ?? name}</h4>
        {state && <span className="pack-state">{state}</span>}
        {action}
      </div>
      {purpose.description && <p className="pack-description">{purpose.description}</p>}
      <details className="pack-details">
        <summary>
          <span className="pack-metadata">{metadata}</span>
          <span className="pack-disclosure">{management ? tz('Manage', '管理') : tz('Details', '详情')}</span>
        </summary>
        <div className="pack-details-body">
          {(pack.provenance || pack.license || pack.modelBackend) && (
            <dl className="pack-facts">
              {pack.provenance && <><dt>{tz('Provenance', '来源标记')}</dt><dd>{provenanceLabel(pack.provenance)}</dd></>}
              {pack.license && <><dt>{tz('License', '许可证')}</dt><dd>{pack.license}</dd></>}
              {pack.modelBackend && <><dt>{tz('Model backend', '推理后端')}</dt><dd>{pack.modelBackend}</dd></>}
            </dl>
          )}
          {children}
        </div>
      </details>
    </article>
  );
}

export function RepositoryPackCard({ pack, size, busy, onInstall, onIgnore }: {
  pack: RepositoryPack;
  size: string;
  busy: boolean;
  onInstall: () => void;
  onIgnore?: () => void;
}) {
  return (
    <PackCard pack={pack} version={pack.version} extra={[size, pack.author].filter(Boolean).join(' · ')}
      action={<button className="btn" type="button" disabled={busy} onClick={onInstall}>{tz('Install', '安装')}</button>}>
      {onIgnore && <div className="pack-actions"><button className="btn" type="button" disabled={busy} onClick={onIgnore}>
        {tz('Ignore this version', '忽略此更新')}
      </button></div>}
    </PackCard>
  );
}

export function InstalledPackCard({ pack, busy, onActivate, onRemove, onUnignore, confirmation }: {
  pack: InstalledPack;
  busy: boolean;
  onActivate: (version: string | null) => void;
  onRemove: (version?: string) => void;
  onUnignore: (version: string) => void;
  confirmation: ReactNode;
}) {
  const active = pack.active === undefined ? pack.version : pack.active;
  const status = active ? tz('Enabled', '已启用') : pack.disabled ? tz('Disabled', '已禁用') : pack.outOfRange
    ? tz('Incompatible', '不兼容') : pack.blocked ? tz('Unavailable', '无法启用') : tz('Not enabled', '未启用');
  const versions = pack.installed ?? [{ version: pack.version }];
  return (
    <PackCard pack={pack} version={active ?? pack.version} state={status} management>
      <div className="pack-actions">
        {active && <button className="btn" type="button" disabled={busy} onClick={() => onActivate(null)}>{tz('Disable', '禁用')}</button>}
        <button className="btn" type="button" disabled={busy} onClick={() => onRemove()}>{tz('Uninstall…', '卸载…')}</button>
      </div>
      {pack.activationError && !active && <p className="pack-message">{pack.activationError}</p>}
      {(versions.length > 1 || !active) && (
        <div className="pack-versions" role="group" aria-label={tz('Installed versions', '已安装版本')}>
          {versions.map(({ version }) => (
            <div className="pack-version" key={version}>
              <span>v{version}{active === version && tz(' · Current', ' · 当前版本')}</span>
              <div className="pack-actions">
                {active !== version && (
                  <button className="btn" type="button" disabled={busy} onClick={() => onActivate(version)}>
                    {active ? tz('Switch to this version', '切换到此版本') : tz('Enable this version', '启用此版本')}
                  </button>
                )}
                {versions.length > 1 && (
                  <button className="btn" type="button" disabled={busy} onClick={() => onRemove(version)}>
                    {tz('Remove version…', '移除此版本…')}
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
      {(pack.ignoredVersions ?? []).map((version) => (
        <div className="pack-version" key={version}>
          <span>v{version}{tz(' · Update ignored', ' · 已忽略更新')}</span>
          <button className="btn" type="button" disabled={busy} onClick={() => onUnignore(version)}>{tz('Stop ignoring', '取消忽略')}</button>
        </div>
      ))}
      {confirmation}
    </PackCard>
  );
}
