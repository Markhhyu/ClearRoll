import type { ReactNode } from 'react';
import { SegmentedSwitch, SoloSections } from '../controls/controls';
import { useI18n } from '../i18n';
import { shownAdjustments, useSession } from '../state/session';
import { settingsStore, useSettings, type ParametersTab } from '../state/settings';
import { isNeutral } from '@shared/adjustments';
import { OutputHistogram } from './OutputHistogram';
import { NegativeTab } from './rail/negative/NegativeTab';
import { FilmTab } from './rail/film/FilmTab';
import { GradeTab } from './rail/grade/GradeTab';
import { MasksAndFrameTab } from './rail/masks/MasksAndFrameTab';

const railTabs = {
  preDev: { panel: NegativeTab, first: 'latitude' },
  film: { panel: FilmTab, first: 'filmFormat' },
  postDev: { panel: GradeTab, first: 'exposure2' },
  masks: { panel: MasksAndFrameTab, first: 'local' },
} satisfies Record<ParametersTab, { panel: () => ReactNode; first: string }>;

export function RightRail() {
  const { t, tz } = useI18n();
  const tab = useSettings((s) => s.parametersTab);
  const solo = useSettings((s) => s.railSoloMode);
  const current = railTabs[tab];
  const openSection = useSettings((s) => s.soloSections?.[tab]);
  const activeSection = openSection === undefined ? current.first : openSection;
  const Panel = current.panel;
  const edited = useSession((s) => shownAdjustments(s).enabled && !isNeutral(shownAdjustments(s)));
  const toggle = (id: string) => settingsStore.getState().setSoloSection(tab, activeSection === id ? null : id);

  return (
    <aside className="rail right" data-testid="right-rail">
      <OutputHistogram />
      <div className="rail-header">
        {t('railParameters')}
        <button type="button" className="btn rail-solo" aria-pressed={solo}
          title={tz('Keep one section open in this panel', '每个标签页只展开一个参数组')}
          onClick={() => settingsStore.getState().set('railSoloMode', !solo)}>
          {tz('Solo', '独显')}
        </button>
      </div>
      <SegmentedSwitch<ParametersTab>
        id="darkroom"
        label={t('railParameters')}
        value={tab}
        onChange={(v) => settingsStore.getState().set('parametersTab', v)}
        options={[
          { value: 'preDev', label: tz('Negative', '底片准备') },
          { value: 'film', label: tz('Film & Print', '胶片与冲印') },
          { value: 'postDev', label: tz('Grade', '调色精修'), marked: edited, markHelp: tz('Output adjustments applied', '已应用成片调整') },
          { value: 'masks', label: tz('Masks & Frame', '蒙版与画幅') },
        ]}
      />
      <div className="hairline" />
      <div className="rail-scroll" role="tabpanel" id="darkroom-panel" aria-labelledby={`darkroom-${tab}`} tabIndex={0} key={tab}>
        <SoloSections value={solo ? { activeSection, toggle } : null}>
          <Panel />
        </SoloSections>
      </div>
    </aside>
  );
}
