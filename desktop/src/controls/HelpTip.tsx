// HelpTip.tsx — compact info icon (`i`) that reveals a hover/focus tooltip.
// Used to keep panels, library cards and settings free of long explanatory paragraphs.

import * as Tooltip from '@radix-ui/react-tooltip';

export interface HelpTipProps {
  text: string;
  label?: string;
  side?: 'top' | 'right' | 'bottom' | 'left';
  testId?: string;
}

export function HelpTip({ text, label, side = 'top', testId }: HelpTipProps) {
  return (
    <Tooltip.Provider delayDuration={180} skipDelayDuration={200}>
      <Tooltip.Root>
        <Tooltip.Trigger asChild>
          <button
            type="button"
            className="help-tip-btn"
            aria-label={label ?? text}
            data-testid={testId}
            onClick={(e) => e.stopPropagation()}
          >
            <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden="true">
              <circle cx="6" cy="6" r="5" stroke="currentColor" strokeWidth="1.15" />
              <circle cx="6" cy="3.6" r="0.7" fill="currentColor" />
              <path d="M6 5.5v3.2" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
            </svg>
          </button>
        </Tooltip.Trigger>
        <Tooltip.Portal>
          <Tooltip.Content className="tooltip help-tip-content" side={side} sideOffset={6} collisionPadding={10}>
            {text}
          </Tooltip.Content>
        </Tooltip.Portal>
      </Tooltip.Root>
    </Tooltip.Provider>
  );
}
