// These functions run inside the page. The tests hand them over as source, so each one stands on its own and finds the
// others on window.demo.

// What a visitor reads in an element. Hidden text reads as nothing.
export function read(el) {
  if (!el) return '';
  const texts = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), seen = [];
  while (texts.nextNode()) {
    const inside = texts.currentNode.parentElement;
    if (!inside.closest('.sr, script, style, noscript') && inside.checkVisibility()) seen.push(texts.currentNode.data);
  }
  return seen.join(' ').replace(/\s+/g, ' ').trim();
}

export function card() {
  const { read } = window.demo, box = document.getElementById('pick');
  const all = (selector) => [...box.querySelectorAll(selector)].map(read);
  return { stop: [read(box.querySelector('h2')), read(box.querySelector('.cap'))], verdict: read(box.querySelector('.verdict')),
    figures: all('.three > div'), steps: all('.steps li'), miss: read(box.querySelector('.miss')) };
}

export function look() {
  const { read, card } = window.demo;
  const all = (selector) => [...document.querySelectorAll(selector)];
  const dots = (id) => (document.getElementById(id).getAttribute('d') || '').split('M').length - 1;
  return {
    top: all('.ways tr').map((row) => [...row.querySelectorAll('td')].map(read).filter(Boolean)),
    clock: all('#clock label').map(read),
    at: document.querySelector('#clock input:checked').value,
    card: card(),
    tries: read(document.querySelector('.tries')),
    planner: read(document.querySelector('.answer .said')),
    list: all('.list button').map((row) => [read(row.children[0]), read(row.children[1]), row.children[2].firstChild.data.replace(/\s+/g, ' '), read(row.querySelector('small'))]),
    letters: { map: all('#m-letters .letter').map(read), chart: all('#p-letters .letter').map(read), picked: all('#m-letters .on').map(read) },
    dots: { map: dots('m-dots'), chart: dots('p-dots'), litMap: dots('m-lit'), litChart: dots('p-lit'), mine: dots('m-me') },
    title: read(document.getElementById('h-all')),
    facts: all('#facts li').map(read),
    source: read(document.getElementById('n-source')),
    said: document.getElementById('say').textContent,
    tip: read(document.getElementById('m-tip')),
    prompt: read(document.getElementById('prompt')),
    legend: all('.keys > span').map(read).filter(Boolean),
  };
}

// One press, by name: 'time 1380', 'station 0', 'show' (the planner's list), 'listed 2', 'over' or 'table'.
export async function act(press) {
  const [what, n] = press.split(' '), nth = (selector) => document.querySelectorAll(selector)[n];
  if (what === 'time') document.querySelector(`#clock input[value="${n}"]`).click();
  if (what === 'station') nth('.known button').click();
  if (what === 'show') document.getElementById('show').click();
  if (what === 'listed') nth('.list button').click();
  if (what === 'over') document.querySelector('.acts .quiet')?.click();       // not there at the start
  if (what === 'table') {
    document.getElementById('table').open = true;
    while (!document.querySelector('#table tbody tr')) await new Promise((done) => { setTimeout(done, 20); });
  }
}

// Picks every stop in the table of one departure time, and notes its row and its card.
export async function everyStop(at) {
  const { read, card, act } = window.demo;
  await act(`time ${at}`);
  await act('table');
  return [...document.querySelectorAll('#table tbody tr')].map((row) => {
    row.querySelector('button').click();
    return { row: [...row.children].map((cell) => read(cell)), card: card() };
  });
}

// Anything that touches, runs off the screen or is too small to press, in the state the page is in.
export function layoutProblems() {
  const found = [], all = (selector, inside = document) => [...inside.querySelectorAll(selector)].filter((el) => el.checkVisibility());
  const name = (el) => `"${el.textContent.trim().slice(0, 28)}"`;
  // The box around the text that shows in an element. The element itself can be wider than what it says.
  const textBox = (el) => {
    const texts = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), range = document.createRange(), lines = [];
    while (texts.nextNode()) {
      if (texts.currentNode.parentElement.closest('.sr')) continue;
      range.selectNodeContents(texts.currentNode);
      lines.push(...[...range.getClientRects()].filter((line) => line.width));
    }
    const edge = (furthest, side) => furthest(...lines.map((line) => line[side]));
    return lines.length && { el, left: edge(Math.min, 'left'), right: edge(Math.max, 'right'), top: edge(Math.min, 'top'), bottom: edge(Math.max, 'bottom') };
  };
  // Texts on the same line need 3 px between them.
  const touch = (a, b) => Math.max(a.left, b.left) - Math.min(a.right, b.right) < 3 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2;
  const rows = [...all('.top, .ways tr, .three, .steps li, .list button, .acts, .known, .keys, .head, thead tr, tbody tr:nth-child(-n+5), .foot, .facts li').map((row) => [...row.children]),
    all('.clock b'), all('.clock small'), all('.where, .osm, .north, .prompt'), all('.tick.x'), [...all('.tick.y'), ...all('.axis.y')], all('.name')];

  const extra = document.documentElement.scrollWidth - document.documentElement.clientWidth;
  if (extra > 0) found.push(`${extra} px wider than the screen`);
  for (const row of rows) {
    const boxes = row.filter((el) => el.checkVisibility()).map(textBox).filter(Boolean);
    boxes.forEach((a, i) => boxes.slice(i + 1).filter((b) => touch(a, b)).forEach((b) => found.push(`${name(a.el)} touches ${name(b.el)}`)));
  }
  for (const [selector, box] of [['.where, #m-tip, .osm, .prompt', 'map'], ['.scroll thead th', 'table']]) {
    const edge = document.getElementById(box).getBoundingClientRect();
    for (const el of all(selector)) {
      const own = textBox(el);
      if (own && (own.left < edge.left || own.right > edge.right + .5 || own.top < edge.top || own.bottom > edge.bottom)) found.push(`${name(el)} leaves the ${box}`);
    }
  }
  // the prices and times at the top stay on one line
  for (const el of all('.ways td')) {
    const own = textBox(el);
    if (own && own.bottom - own.top > 1.5 * parseFloat(getComputedStyle(el).lineHeight)) found.push(`${name(el)} is broken over lines`);
  }
  // the name on the map hides no letter
  const tip = document.getElementById('m-tip').getBoundingClientRect();
  for (const el of all('#m-letters .letter:not(.on)')) {
    const own = el.getBoundingClientRect();
    if (Math.min(own.right, tip.right) - Math.max(own.left, tip.left) > 1 && Math.min(own.bottom, tip.bottom) - Math.max(own.top, tip.top) > 1) found.push(`the name hides ${name(el)}`);
  }
  // the prompt on the map hides no stop
  for (const el of all('.prompt').filter((prompt) => prompt.checkVisibility())) {
    const own = el.getBoundingClientRect(), map = document.querySelector('#map svg').getBoundingClientRect();
    const stops = [...document.getElementById('m-dots').getAttribute('d').matchAll(/M([\d.-]+) ([\d.-]+)/g)].map(([, x, y]) => [map.left + x / 10000 * map.width, map.top + y / 6650 * map.height]);
    const hidden = stops.filter(([x, y]) => x > own.left - 1 && x < own.right + 1 && y > own.top - 1 && y < own.bottom + 1).length;
    if (hidden) found.push(`the prompt hides ${hidden} stops`);
  }
  for (const el of all('button, .clock label')) {
    const { width, height } = el.getBoundingClientRect();
    if (height < (el.closest('.scroll') ? 18 : 36) || width < 30) found.push(`${name(el)} is ${Math.round(width)} by ${Math.round(height)} px`);
  }
  return found;
}

// The text that stands out least from what is behind it, and by how much (WCAG 2 contrast).
export function weakestContrast() {
  const rgba = (color) => { const [r, g, b, a = 1] = color.match(/[\d.]+/g).map(Number); return [r, g, b, a]; };
  const over = (top, under) => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3]));
  const behind = (el) => (el ? over(rgba(getComputedStyle(el).backgroundColor), behind(el.parentElement)) : [255, 255, 255]);
  const linear = (value) => (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
  const luminance = ([r, g, b]) => 0.2126 * linear(r / 255) + 0.7152 * linear(g / 255) + 0.0722 * linear(b / 255);
  const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let weakest = [Infinity, ''];
  while (texts.nextNode()) {
    const el = texts.currentNode.parentElement, text = texts.currentNode.data.trim();
    if (!text || el.closest('.sr, script, style, noscript, :disabled') || !el.checkVisibility()) continue;
    const under = behind(el), color = rgba(getComputedStyle(el).color);
    for (let up = el; up; up = up.parentElement) color[3] *= Number(getComputedStyle(up).opacity);
    const [dark, light] = [luminance(over(color, under)), luminance(under)].sort((a, b) => a - b);
    const ratio = (light + 0.05) / (dark + 0.05);
    if (ratio < weakest[0]) weakest = [Math.round(ratio * 100) / 100, text];
  }
  return weakest;
}
