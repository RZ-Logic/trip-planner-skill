// Takes pictures of the page as this browser draws it, for a look by eye: node test/shots.mjs FOLDER
// A phone and a desktop, dark and light, before the first pick and with a pick and the planner's list.
import { BROWSER, launch, openPage, serve } from './browser.mjs';

const folder = process.argv[2] || 'shots', ends = [], t = { after: (end) => ends.unshift(end) };
try {
  const [browser, site] = await Promise.all([launch(t), serve(t)]);
  for (const [screen, width, height] of [['phone', 390, 664], ['desktop', 1280, 900]]) {
    for (const colorScheme of ['dark', 'light']) {
      const page = await openPage(t, browser, site.url, { viewport: { width, height }, deviceScaleFactor: 2, colorScheme });
      const picture = (state) => page.screenshot({ path: `${folder}/${BROWSER}-${screen}-${colorScheme}-${state}.png`, fullPage: true });
      await picture('start');
      await page.evaluate(async () => { for (const press of ['station 0', 'show']) await window.demo.act(press); });
      await picture('picked');
    }
  }
} finally {
  for (const end of ends) await end();
}
