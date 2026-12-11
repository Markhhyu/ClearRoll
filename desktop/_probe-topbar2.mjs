import { chromium } from '@playwright/test';

const browser = await chromium.launch({ args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
const page = await browser.newPage({ viewport: { width: 1000, height: 960 } });
await page.goto('http://127.0.0.1:5173/?open=');
await page.waitForFunction(() => window.__spk?.sessionStore?.getState()?.selection, null, { timeout: 40000 });
await page.evaluate(() => {
  const app = window.__spk;
  const settings = app.settingsStore.getState();
  settings.set('interfaceScale', 130);
  settings.set('language', 'simplifiedChinese');
  settings.set('leftWidth', 380);
  settings.set('rightWidth', 364);
  app.sessionStore.setState({ displaySpace: 'display-p3', view: { fit: false, zoom: 16, cx: .5, cy: .5 } });
});
await page.waitForTimeout(1500);
const info = await page.evaluate(() => {
  const bar = document.querySelector('[data-testid="topbar"]');
  const controls = bar.querySelector('.topbar-controls');
  const groups = [...controls.children].map((g) => {
    const s = getComputedStyle(g);
    const r = g.getBoundingClientRect();
    return {
      cls: g.className,
      width: Math.round(r.width),
      flex: s.flex,
      wrap: s.flexWrap,
      minWidth: s.minWidth,
      children: [...g.children].map((c) => `${c.tagName}:${Math.round(c.getBoundingClientRect().width)}`).join(' '),
    };
  });
  const cs = getComputedStyle(controls);
  return { barWidth: Math.round(bar.getBoundingClientRect().width), controlsWidth: Math.round(controls.getBoundingClientRect().width), controlsDisplay: cs.display + '/' + cs.flexWrap, groups };
});
console.log(JSON.stringify(info, null, 2));
await browser.close();
