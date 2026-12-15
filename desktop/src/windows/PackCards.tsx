import type { ReactNode } from 'react';
import { t } from '../i18n';
import type { InstalledPack, RepositoryPack } from '../ports/packs';

type PackInfo = Pick<InstalledPack, 'id' | 'name' | 'kind' | 'license' | 'provenance'>
  & Partial<Pick<InstalledPack, 'modelTask' | 'modelBackend' | 'description'>>;

// The signed repository index has no model task field. Installed descriptors take precedence.
const repositoryModelTasks = new Map([
  ['app.clearroll.model.portrait', 'portrait'],
  ['app.clearroll.model.big-lama-fp16', 'inpaint-fast'],
  ['app.clearroll.model.birefnet-lite', 'subject-segmentation'],
  ['app.spektralab.model.isnet-general-use', 'subject-segmentation'],
  ['app.clearroll.model.sd15-inpaint-q8', 'inpaint-smart'],
  ['app.clearroll.model.smart-inpaint-q4', 'inpaint-smart'],
]);

function packPurpose(pack: PackInfo) {
  const task = pack.kind === 'model' ? pack.modelTask ?? repositoryModelTasks.get(pack.id) : undefined;
  switch (task) {
    case 'portrait': return {
      title: t('packCards.portrait'),
      description: t('packCards.portraitPurpose'),
    };
    case 'inpaint-fast': return {
      title: t('packCards.fastRemoval'),
      description: t('packCards.fillsBrushedAreasAfterRemovingSmallDistractions'),
    };
    case 'subject-segmentation': return {
      title: t('packCards.aiSubjectMasks'),
      description: pack.id === 'app.clearroll.model.birefnet-lite' || pack.id === 'app.spektralab.model.isnet-general-use'
        ? t('packCards.exclusiveSubjectModels')
        : t('packCards.createsASubjectMaskToSeparateA'),
    };
    case 'inpaint-smart': return {
      title: t('packCards.smartRemoval'),
      description: t('packCards.generativelyFillsTheSpaceLeftByPeople'),
    };
  }
  return { title: null, description: pack.description?.trim() || kindPurpose(pack.kind) };
}

function kindPurpose(kind: string | null) {
  switch (kind) {
    case 'profile': return t('packCards.addsFilmOrPaperProfilesToThe');
    case 'preset': return t('packCards.addsAPresetForEditingOrExport');
    case 'border': return t('packCards.addsAPaperBorderStyleForPhotos');
    case 'watermark-template': return t('packCards.addsAWatermarkTemplateToTheExport');
    case 'lut': return t('packCards.aColorLookupTableThatCanBe');
    case 'model': return t('packCards.addsAnAiModelToTheEditor');
    default: return null;
  }
}

function provenanceLabel(value: string) {
  switch (value) {
    case 'measured': return t('packCards.measured');
    case 'estimated': return t('packCards.estimated');
    case 'community': return t('packCards.community');
    case 'unsourced': return t('packCards.unspecifiedSource');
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
          <span className="pack-disclosure">{management ? t('packCards.manage') : t('packCards.details')}</span>
        </summary>
        <div className="pack-details-body">
          {(pack.provenance || pack.license || pack.modelBackend) && (
            <dl className="pack-facts">
              {pack.provenance && <><dt>{t('packCards.provenance')}</dt><dd>{provenanceLabel(pack.provenance)}</dd></>}
              {pack.license && <><dt>{t('packCards.license')}</dt><dd>{pack.license}</dd></>}
              {pack.modelBackend && <><dt>{t('packCards.modelBackend')}</dt><dd>{pack.modelBackend}</dd></>}
            </dl>
          )}
          {children}
        </div>
      </details>
    </article>
  );
}

export function isRecommendedSubjectModel(pack: RepositoryPack) {
  return pack.kind === 'model' && pack.id === 'app.clearroll.model.birefnet-lite';
}

function subjectModelLabel(pack: RepositoryPack) {
  if (isRecommendedSubjectModel(pack)) return t('packCards.recommended');
  if (pack.kind === 'model' && pack.id === 'app.spektralab.model.isnet-general-use') return t('packCards.legacy');
  return undefined;
}

export function RepositoryPackCard({ pack, size, busy, onInstall, onIgnore }: {
  pack: RepositoryPack;
  size: string;
  busy: boolean;
  onInstall: () => void;
  onIgnore?: () => void;
}) {
  return (
    <PackCard pack={pack} version={pack.version} state={subjectModelLabel(pack)} extra={[size, pack.author].filter(Boolean).join(' · ')}
      action={<button className="btn" type="button" disabled={busy} onClick={onInstall}>{t('packCards.install')}</button>}>
      {onIgnore && <div className="pack-actions"><button className="btn" type="button" disabled={busy} onClick={onIgnore}>
        {t('packCards.ignoreThisVersion')}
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
  const status = active ? t('packCards.enabled') : pack.disabled ? t('packCards.disabled') : pack.outOfRange
    ? t('packCards.incompatible') : pack.blocked ? t('packCards.unavailable') : t('packCards.notEnabled');
  const versions = pack.installed ?? [{ version: pack.version }];
  return (
    <PackCard pack={pack} version={active ?? pack.version} state={status} management>
      <div className="pack-actions">
        {active && <button className="btn" type="button" disabled={busy} onClick={() => onActivate(null)}>{t('packCards.disable')}</button>}
        <button className="btn" type="button" disabled={busy} onClick={() => onRemove()}>{t('packCards.uninstall')}</button>
      </div>
      {pack.activationError && !active && <p className="pack-message">{pack.activationError}</p>}
      {(versions.length > 1 || !active) && (
        <div className="pack-versions" role="group" aria-label={t('packCards.installedVersions')}>
          {versions.map(({ version }) => (
            <div className="pack-version" key={version}>
              <span>v{version}{active === version && t('packCards.current')}</span>
              <div className="pack-actions">
                {active !== version && (
                  <button className="btn" type="button" disabled={busy} onClick={() => onActivate(version)}>
                    {active ? t('packCards.switchToThisVersion') : t('packCards.enableThisVersion')}
                  </button>
                )}
                {versions.length > 1 && (
                  <button className="btn" type="button" disabled={busy} onClick={() => onRemove(version)}>
                    {t('packCards.removeVersion')}
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
      {(pack.ignoredVersions ?? []).map((version) => (
        <div className="pack-version" key={version}>
          <span>v{version}{t('packCards.updateIgnored')}</span>
          <button className="btn" type="button" disabled={busy} onClick={() => onUnignore(version)}>{t('packCards.stopIgnoring')}</button>
        </div>
      ))}
      {confirmation}
    </PackCard>
  );
}
