import { useImperativeHandle, useRef, useState, type Ref } from 'react';
import type { SubjectOutcome } from '@shared/protocol';
import { useI18n } from '../i18n';

/** A live request can produce usable coverage without using the selected model. */
export function SubjectNotice({ outcome, overlay }: { outcome?: SubjectOutcome; overlay?: boolean }) {
  const { t } = useI18n();
  if (!outcome || (outcome.source === 'ai' && !outcome.cpu_fallback)) return null;
  const message = outcome.source === 'colour' ? t('subjectOutcome.colour')
    : outcome.source === 'ellipse' ? t('subjectOutcome.ellipse')
    : outcome.source === 'ai' ? t('subjectOutcome.cpu')
    : t('subjectOutcome.unknown');
  return (
    <div className={overlay ? 'canvas-message' : 'caption'} role="status"
      data-testid="subject-outcome" data-source={outcome.source} data-reason={outcome.reason}>
      {message}
    </div>
  );
}

export interface LinearSubjectDisplay {
  show(print?: SubjectOutcome, local?: SubjectOutcome): void;
}

/** Only surface a prepared preview's result once the renderer actually draws it.
 * Drag updates reuse the same two records, without writing to the session. */
export function LinearSubjectNotice({ ref, hidden }: { ref: Ref<LinearSubjectDisplay>; hidden: boolean }) {
  const last = useRef<SubjectOutcome | undefined>(undefined);
  const [visible, setVisible] = useState<SubjectOutcome>();
  useImperativeHandle(ref, () => ({
    show(print, local) {
      // A heuristic in either pass takes priority over a change of provider.
      const next = local && local.source !== 'ai' ? local
        : print && print.source !== 'ai' ? print
        : local?.cpu_fallback ? local : print?.cpu_fallback ? print : undefined;
      if (last.current === next) return;
      last.current = next;
      setVisible(next);
    },
  }), []);
  return hidden ? null : <SubjectNotice outcome={visible} overlay />;
}
