// Opens the page in a real browser. TEST_BROWSER picks it: chromium (default), firefox or webkit as installed by
// `npx playwright install <name>`, or chrome or msedge as installed on this computer.
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createContext, runInContext } from 'node:vm';
import * as playwright from 'playwright';
import * as inpage from './inpage.mjs';

export const BROWSER = process.env.TEST_BROWSER || 'chromium';
export const file = (path) => readFileSync(new URL(`../${path}`, import.meta.url));
export const HTML = file('index.html').toString('utf8');

// The recording, read the way the page reads it.
const scope = createContext({ window: {} });
runInContext(file('data.js').toString('utf8'), scope);
export const DATA = JSON.parse(JSON.stringify(scope.window.RECORDED));

// The page sits in a folder on GitHub Pages, so it does here too. `html` can be a changed copy of it. `asked` lists
// every address that was asked for.
const FOLDER = '/trip-planner-skill/';
export async function serve(t, html = HTML) {
  const asked = [];
  const server = createServer((request, response) => {
    asked.push(request.url);
    const [type, body] = { [FOLDER]: ['text/html', html], [`${FOLDER}data.js`]: ['text/javascript', file('data.js')] }[request.url] || [];
    if (!body) { response.writeHead(404).end(); return; }
    response.writeHead(200, { 'content-type': `${type}; charset=utf-8` }).end(body);
  });
  await new Promise((ready) => { server.listen(0, '127.0.0.1', ready); });
  t.after(() => { server.close(); server.closeAllConnections(); });
  return { url: `http://127.0.0.1:${server.address().port}${FOLDER}`, asked };
}

export async function launch(t) {
  const browser = await (['chrome', 'msedge'].includes(BROWSER)
    ? playwright.chromium.launch({ channel: BROWSER }) : playwright[BROWSER].launch());
  t.after(() => browser.close());
  return browser;
}

// The functions of inpage.mjs are on window.demo. `problems` collects errors and console messages.
const TOOLS = `window.demo = { ${Object.entries(inpage).map(([name, fn]) => `${name}: ${fn}`).join(',\n')} };`;
export async function openPage(t, browser, url, options = {}) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce', ...options });
  t.after(() => context.close());
  const page = await context.newPage();
  page.problems = [];
  page.on('console', (message) => page.problems.push(message.text()));
  page.on('pageerror', (error) => page.problems.push(String(error)));
  await page.addInitScript(TOOLS);
  await page.goto(url);
  return page;
}
