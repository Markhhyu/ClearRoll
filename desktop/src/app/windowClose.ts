import { platform } from '../platform';
import { canCloseWindow, prepareWindowClose } from '../state/session';

export function createWindowCloseHandler() {
  let checkingClose = false;
  return async (event: { preventDefault(): void }) => {
    if (checkingClose) {
      event.preventDefault();
      return;
    }
    checkingClose = true;
    try {
      // A microtask can edit the document after preparation resolves.
      // Keep the final check synchronous with the close decision.
      if (!await prepareWindowClose() || !canCloseWindow()) event.preventDefault();
    } catch (error) {
      event.preventDefault();
      platform().log('error', String(error));
    } finally {
      checkingClose = false;
    }
  };
}
