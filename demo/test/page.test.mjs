// The page shows what the planner answered, for every stop of the evening, and it works for a visitor: by mouse, by
// keyboard and by touch, without scripts, at any width, in dark and light. It asks the network for nothing else.
import { after, test } from 'node:test';
import assert from 'node:assert/strict';
import { isDeepStrictEqual } from 'node:util';
import { BROWSER, DATA, HTML, launch, openPage, serve } from './browser.mjs';
import { expected, samePlace, source } from './expected.mjs';

const EVENING = expected(DATA), SOURCE = source(DATA);
const nine = EVENING.find((hour) => hour.time === '21:00');
const [browser, site] = await Promise.all([launch({ after }), serve({ after })]);
const open = (t, options) => openPage(t, browser, site.url, options);
const see = (page) => page.evaluate(() => window.demo.look());
const act = (page, ...presses) => page.evaluate(async (list) => { for (const press of list) await window.demo.act(press); }, presses);
// What the page shows, once nothing on it moves any more.
async function settled(page) {
  for (let last = '', still = 0; still < 3;) {
    const now = await page.evaluate(() => ['bus', 'm-lit', 'p-dots'].map((id) => document.getElementById(id).getAttribute('d')).join());
    still = now === last ? still + 1 : 0;
    last = now;
    await page.waitForTimeout(60);
  }
  return see(page);
}
// Where a stop is on the screen.
async function spot(page, name, hour = nine) {
  await page.locator('#map').scrollIntoViewIfNeeded();
  const box = await page.locator('#map').boundingBox(), stop = hour.stops.find((s) => s.name === name);
  return [box.x + 1 + (stop.x / 10000) * (box.width - 2), box.y + 1 + (stop.y / 6650) * (box.height - 2)];
}

// ---- The page against the reference, one departure time at a time. Each check notes what the page shows next to what
// it has to show.

// Every stop: its row in the table, and its card.
async function everyStop(page, hour) {
  const seen = await page.evaluate((at) => window.demo.everyStop(at), hour.at);
  // the least beaten first, then the earliest, then the cheapest
  const order = hour.stops.map((_, i) => i).sort((a, b) => hour.beaten[a] - hour.beaten[b]
    || hour.stops[a].minute - hour.stops[b].minute || hour.stops[a].dollars - hour.stops[b].dollars || a - b);
  return [['number of rows', seen.length, order.length],
    ...order.map((i, n) => [`row ${n + 1}`, seen[n], { row: hour.table[i], card: hour.cards[i] }])];
}

// The figures at the top, the planner's list, the map, the chart and the text beside it.
async function everythingElse(page, hour) {
  const all = hour.stops.length, letters = hour.list.map(([letter]) => letter);
  await act(page, `time ${hour.at}`);
  const before = await see(page);
  await act(page, 'show');
  const shown = await see(page), ANY = 'A stop you could use', LISTED = 'A On the planner’s list';
  const notes = [
    ['top', before.top, hour.top],
    ['departure times', before.clock, EVENING.map((h) => `${h.time} ${h.stops.length}`)],
    ['the one picked', before.at, String(hour.at)],
    ['title', before.title, `All ${all} stops, leaving at ${hour.time}`],
    ['facts', before.facts, hour.facts],
    ['what the planner says', before.planner, hour.planner],
    ['where the numbers come from', before.source, SOURCE],
    ['dots', [before.dots.map, before.dots.chart, before.dots.litMap, before.list.length], [all, all, 0, 0]],
    ['legend', [before.legend, shown.legend], [[ANY], [ANY, LISTED]]],
    ['prompt', [before.prompt, shown.prompt].map((text) => text.replace('Tap', 'Click')), Array(2).fill('Click a dot to try it')],
    ['the list', shown.list, hour.list],
    ['its letters', [shown.letters.map, shown.letters.chart], [letters, letters]],
  ];
  for (const [n, [letter, name]] of hour.list.entries()) {
    await act(page, `listed ${n}`);
    const now = await see(page);
    notes.push([`stop ${letter}`, [now.card.stop[0], now.card.verdict, now.letters.picked, now.legend, now.prompt],
      [name, `Nothing beats it It is stop ${letter} on the planner’s list.`, [letter], [ANY, 'Your pick', LISTED], '']]);
  }
  return notes;
}

// Each stop of the list, at every other departure time: the same stop, one within 200 m of it, or none.
async function samePlaces(page, hour) {
  const notes = [];
  for (const [n, picked] of hour.listed.entries()) {
    await act(page, 'over', `time ${hour.at}`, 'show', `listed ${n}`);
    const { card } = await see(page);
    for (const other of EVENING) {
      await act(page, `time ${other.at}`);
      const now = samePlace(picked, other), seen = await see(page);
      notes.push([`${picked.name} at ${other.time}`, [seen.card.stop, seen.dots.mine],
        now ? [other.cards[now.plan].stop, 1] : [[`At ${other.time} the planner offers no trip from ${picked.name}`, 'Not at this hour'], 0]]);
    }
    await act(page, `time ${hour.at}`);
    notes.push([`${picked.name} and back`, (await see(page)).card, card]);
  }
  return notes;
}

const wrong = (notes) => notes.filter(([, shown, right]) => !isDeepStrictEqual(shown, right));

for (const hour of EVENING) {
  test(`${hour.time}: every stop says what the planner answered, and so does the rest`, async (t) => {
    const page = await open(t);
    for (const check of [everythingElse, samePlaces, everyStop]) assert.deepEqual(wrong(await check(page, hour)).slice(0, 3), [], check.name);
    assert.deepEqual(page.problems, []);
  });
}

test('a page with one mistake in it is caught', async (t) => {
  const mistakes = {
    'an equal price no longer beats': [everyStop, 'a.price <= b.price && a.changes <= b.changes\n', 'a.price < b.price && a.changes <= b.changes\n'],
    'half a dollar always goes up': [everyStop, 'return sum % 1 === .5 && up % 2 ? up - 1 : up;', 'return up;'],
    'the planner asks for a quarter off, not a fifth': [everyStop, 'if (saved < run.uber.cents / 500)', 'if (saved < run.uber.cents / 400)'],
    'a second fare is left out': [everyStop, 'i >= last && agency', 'i > last + 1 && agency'],
    'the Uber is booked a minute late': [everyStop, '`by ${clock(p.book)}`', '`by ${clock(p.book + 1)}`'],
    'arriving together with transit alone counts as sooner': [everythingElse, 'p.arrives >= run.alone.arrives', 'p.arrives > run.alone.arrives'],
    'the legend shows a better stop when there is none': [everythingElse, "$('key-lit').hidden = !lit.size;", "$('key-lit').hidden = !mine;"],
    'the same place is looked for within 100 m': [samePlaces, '<= 200 * MAP.metre', '<= 100 * MAP.metre'],
  };
  for (const [name, [check, from, to]] of Object.entries(mistakes)) {
    await t.test(name, async (part) => {
      assert.equal(HTML.split(from).length, 2, 'it is on the page once');
      const copy = await serve(part, HTML.replace(from, () => to));
      const page = await openPage(part, browser, copy.url);
      let caught = 0;
      for (const hour of EVENING) caught ||= wrong(await check(page, hour)).length;
      assert.ok(caught, 'nothing was noticed');
    });
  }
});

test('mouse: pick a stop on the map, do better twice, and nothing lights up any more', async (t) => {
  const page = await open(t, { reducedMotion: 'no-preference' });
  const counts = [];
  for (const name of ['Oakville GO', 'Lisgar GO Bus', 'Derry Rd. W. at Ninth Line']) {
    const at = await spot(page, name), beaten = nine.beaten[nine.stops.findIndex((s) => s.name === name)];
    await page.mouse.move(...at);
    assert.equal((await see(page)).tip, name);
    await page.mouse.click(...at);
    const seen = await settled(page);
    counts.push(beaten);
    assert.deepEqual([seen.card.stop[0], seen.dots.litMap, seen.dots.litChart, seen.dots.mine], [name, beaten, beaten, 1]);
    assert.equal(seen.tries, counts.length > 1 ? `Your tries: ${counts.join(' → ')}` : '');
    assert.deepEqual(seen.legend, ['A stop you could use', 'Your pick', ...beaten ? ['Better than your pick'] : []]);
  }
  assert.deepEqual(counts, [275, 65, 0]);
  await page.getByRole('button', { name: 'Start over' }).click();
  const seen = await settled(page);
  assert.deepEqual([seen.card.stop, seen.dots.litMap, seen.dots.mine, seen.tries, seen.legend, seen.prompt],
    [['Pick a stop', 'Your move'], 0, 0, '', ['A stop you could use'], 'Click a dot to try it']);
  assert.deepEqual(page.problems, []);
});

test('keyboard: from stop to stop, from hour to hour, without a mouse', async (t) => {
  const page = await open(t);
  const press = async (...keys) => { for (const key of keys) await page.keyboard.press(key); };
  await page.locator('#map').focus();
  await press('ArrowRight');
  const first = (await see(page)).said;
  assert.ok(nine.stops.some((s) => s.name === first), first);
  await press('ArrowRight', 'ArrowDown', 'Enter');
  let seen = await see(page);
  assert.ok(seen.said.startsWith(`${seen.card.stop[0]}: `), seen.said);
  assert.equal(seen.dots.litMap, Number(seen.card.verdict.split(' ')[0]) || 0);

  await page.locator('#show').focus();
  await press('Enter');
  seen = await see(page);
  assert.equal(seen.list.length, nine.list.length);
  assert.equal(await page.evaluate(() => document.activeElement.id), 'show', 'focus stays on the button');
  await page.locator('.list button').nth(3).focus();
  await press('Enter');
  seen = await see(page);
  assert.equal(seen.card.stop[0], nine.list[3][1]);
  assert.equal(await page.evaluate(() => document.activeElement.textContent.slice(0, 1)), 'D', 'focus stays on the stop');
  await page.locator('#clock input:checked').focus();
  await press('ArrowRight');
  seen = await see(page);
  assert.equal(seen.at, '1290');
  await page.locator('.osm a').focus();
  await press('ArrowDown');
  assert.equal((await see(page)).tip, seen.tip, 'a key pressed on the link is the link’s own');
});

test('touch: a tap near a stop picks it', async (t) => {
  const phone = { viewport: { width: 390, height: 664 }, hasTouch: true, deviceScaleFactor: 2 };
  const page = await open(t, BROWSER === 'firefox' ? phone : { ...phone, isMobile: true });
  const [x, y] = await spot(page, 'Oakville GO'), finger = await page.evaluate(() => matchMedia('(pointer: coarse)').matches);
  assert.equal((await see(page)).prompt, `${finger ? 'Tap' : 'Click'} a dot to try it`);
  await page.touchscreen.tap(x + 6, y + 6);
  const seen = await see(page);
  assert.deepEqual([seen.card.stop[0], seen.prompt], ['Oakville GO', '']);
});

test('accessibility tree: names and roles', async (t) => {
  const page = await open(t);
  const tree = await page.locator('main').ariaSnapshot();
  for (const part of ['heading "Try to beat the planner."', 'rowheader "Uber all the way"', 'application "Map of the stops. Arrow keys move from stop to stop, Enter picks one."',
    'group "When you leave"', 'radio "21:00 610 stops" [checked]', 'region "Your pick"', 'button "Oakville GO"', 'region "The planner’s list"', 'button "Show the planner’s list"',
    'heading "All 610 stops, leaving at 21:00"']) assert.ok(tree.includes(part), `${part}\n${tree.slice(0, 3000)}`);
});

test('the page asks for its two files only, stores nothing and blocks outside requests', async (t) => {
  const own = await serve(t);
  const page = await openPage(t, browser, own.url);
  await act(page, 'station 1', 'show', 'time 1350', 'table');
  assert.deepEqual(await page.evaluate(() => [document.cookie, localStorage.length, sessionStorage.length]), ['', 0, 0]);
  const blocked = await page.evaluate(async () => {
    const seen = new Set();
    document.addEventListener('securitypolicyviolation', (e) => seen.add(e.effectiveDirective));
    await fetch('/anything').catch(() => {});
    new Image().src = '/anything.png';
    await new Promise((done) => { setTimeout(done, 200); });
    return [...seen].sort();
  });
  assert.deepEqual(blocked, ['connect-src', 'img-src']);
  assert.deepEqual(own.asked, ['/trip-planner-skill/', '/trip-planner-skill/data.js']);
});

test('without JavaScript the page says so and leaves the empty parts out', async (t) => {
  const context = await browser.newContext({ javaScriptEnabled: false });
  t.after(() => context.close());
  const page = await context.newPage();
  await page.goto(site.url);
  const shown = (selector) => page.locator(selector).first().isVisible();
  assert.deepEqual([await shown('noscript .lead'), await shown('#board'), await shown('.all'), await shown('.ways'), await shown('.notes')], [true, false, false, false, true]);
});

test('without its data the page says so and leaves the empty parts out', async (t) => {
  const lost = await serve(t, HTML.replace('<script src="data.js">', '<script src="lost.js">'));
  const page = await openPage(t, browser, lost.url);
  const shown = (selector) => page.locator(selector).first().isVisible();
  assert.deepEqual([await shown('#lost'), await shown('#board'), await shown('.all'), await shown('.ways'), await shown('.notes')], [true, false, false, false, true]);
});

// A walk through what the page can look like. The third stop of the list is not there at 23:30.
const PRESSES = ['', 'station 2', 'show', 'listed 2', 'table', 'time 1380', 'time 1410', 'time 1260', 'over', 'time 1200', 'station 0'];
test('nothing touches or runs off the screen, from 320 to 2560 px wide', async (t) => {
  const page = await open(t), found = {};
  for (const width of [320, 344, 360, 390, 430, 540, 700, 735, 737, 820, 1024, 1087, 1089, 1180, 1280, 1440, 1920, 2560]) {
    await page.setViewportSize({ width, height: 800 });
    await page.reload();
    for (const press of PRESSES) {
      await act(page, press);
      // every problem once at each width, with the press that first showed it
      for (const problem of await page.evaluate(() => window.demo.layoutProblems())) (found[`${width} px`] ??= {})[problem] ??= press || 'opening';
    }
  }
  assert.deepEqual(found, {});
});

test('text at twice its size on a small phone: every stop can still be picked', async (t) => {
  const page = await open(t, { viewport: { width: 320, height: 568 } });
  await page.evaluate(() => { document.documentElement.style.fontSize = '200%'; });
  const seen = await page.evaluate((at) => window.demo.everyStop(at), nine.at);
  assert.equal(new Set(seen.map(({ card }) => card.stop.join())).size, new Set(nine.cards.map(({ stop }) => stop.join())).size);
  assert.deepEqual(page.problems, []);
});

for (const colorScheme of ['dark', 'light']) {
  test(`${colorScheme}: every text stands out from what is behind it`, async (t) => {
    const page = await open(t, { colorScheme });
    for (const press of PRESSES) {
      await act(page, press);
      const [ratio, text] = await page.evaluate(() => window.demo.weakestContrast());
      assert.ok(ratio >= 4.5, `${press || 'opening'}: "${text}" has ${ratio}`);
    }
  });
}
