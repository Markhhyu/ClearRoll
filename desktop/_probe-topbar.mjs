import { chromium } from '@playwright/test';

// Measures whether every visible topbar button sits inside the bar at a few
// narrow widths, the same check toolbar-feedback.spec.ts makes.
const browser = await chromium.launch({ args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
for (const width of [1100, 1000, 900, 820]) {
  const page = await browser.newPage({ viewport: { width, height: 960 } });
  await page.goto('http://127.0.0.1:5173/?open=');
  await page.waitForFunction(() => window.__spk?.sessionStore?.getState()?.selection, null, { timeout: 40000 });
  await page.evaluate((w) => {
    const app = window.__spk;
    const settings = app.settingsStore.getState();
    settings.set('interfaceScale', 130);
    settings.set('language', 'simplifiedChinese');
    settings.set('leftWidth', 380);
    settings.set('rightWidth', 364);
    app.settingsStore.setState?.({});
    app.sessionStore.setState({ displaySpace: 'display-p3', view: { fit: false, zoom: 16, cx: .5, cy: .5 } });
    void w;
  }, width);
  await page.waitForTimeout(1500);
  const result = await page.evaluate(() => {
    const bar = document.querySelector('[data-testid="topbar"]');
    if (!bar) return { error: 'no topbar' };
    const rect = bar.getBoundingClientRect();
    const buttons = [...bar.querySelectorAll('button')].filter((b) => b.getBoundingClientRect().width > 0);
    const outside = buttons.map((b) => {
      const r = b.getBoundingClientRect();
      const inside = r.left >= rect.left - 1 && r.right <= rect.right + 1 && r.top >= rect.top - 1 && r.bottom <= rect.bottom + 1;
      return { name: b.getAttribute('title') ?? b.textContent, inside, right: Math.round(r.right), barRight: Math.round(rect.right) };
    }).filter((x) => !x.inside);
    return { barWidth: Math.round(rect.width), barHeight: Math.round(rect.height), outside };
  });
  console.log(width, JSON.stringify(result));
  await page.close();
}
await browser.close();
