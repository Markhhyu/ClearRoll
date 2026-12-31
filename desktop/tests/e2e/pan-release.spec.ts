import { expect, test } from '@playwright/test';

test('pan ignores a foreign cancellation and drops queued moves on loss of capture', async ({ page }) => {
  await page.goto('/?open=&testBridge=1');
  await expect(page.getByTestId('tier-badge')).toHaveText('full', { timeout: 25_000 });
  await page.keyboard.press('.');
  const canvas = page.getByTestId('canvas');
  const box = (await canvas.boundingBox())!;
  const x = box.x + box.width / 2, y = box.y + box.height / 2;
  const center = () => page.evaluate(() =>
    (window as unknown as { __spk: { sessionStore: { getState(): { view: { cx: number } } } } })
      .__spk.sessionStore.getState().view.cx);
  await canvas.evaluate(el => {
    el.addEventListener('pointerdown', event => {
      el.setAttribute('data-test-pointer', String((event as PointerEvent).pointerId));
    }, { once: true });
  });
  await page.mouse.move(x, y);
  await page.mouse.down({ button: 'middle' });
  const id = Number(await canvas.getAttribute('data-test-pointer'));
  expect(id).toBeGreaterThan(0);
  const initial = await center();
  await canvas.dispatchEvent('pointercancel', { pointerId: id + 1 });
  await page.mouse.move(x - 35, y);
  await expect.poll(center).toBeGreaterThan(initial);
  const moved = await center();
  // Cancel in the same tick, before the queued movement reaches the canvas.
  await canvas.evaluate(async (el, pointerId) => {
    el.dispatchEvent(new PointerEvent('pointermove', { pointerId, bubbles: true, clientX: 5, clientY: 5 }));
    el.dispatchEvent(new PointerEvent('lostpointercapture', { pointerId, bubbles: true }));
    await new Promise<void>(done => requestAnimationFrame(() => done()));
  }, id);
  await page.mouse.move(x + 35, y);
  await page.mouse.up({ button: 'middle' });
  expect(await center()).toBe(moved);
});
