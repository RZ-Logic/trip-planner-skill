# `demo/`: try to beat the planner

A page where a visitor plays against the planner. It is a Tuesday night, and the trip is Milton Community Park to Square One in Mississauga. Pick the stop where you would get out of the Uber and take transit, and every stop that beats yours lights up. Then look at the planner's own list.

**Live at https://rz-logic.github.io/trip-planner-skill/**, on GitHub Pages. The page plans nothing: it shows what `trip_hubs.py` answered for that evening, for every stop from which transit still gets there, at eight departure times.

## Files

| File | Purpose |
|---|---|
| `index.html` | The whole page: markup, styles, drawings and script in one file, with no build step. It loads `data.js` and nothing else, and its own content security policy blocks every outside request |
| `data.js` | The recorded answers, 300 KB, or about 80 KB as sent. The comment at its top says what each number is |
| `record.py` | Asks the planner and writes `data.js` |
| `share.png` | The picture that link previews show |
| `test/`, `package.json`, `package-lock.json` | The browser tests and their one pinned tool, Playwright. Not published |

The page sends nothing and stores nothing. GitHub logs the IP address of everyone who visits a Pages site, for security.

## What is recorded and what the page works out

**Recorded, as the planner gave it:** for each stop, the ride's distance, time and price, when to book it, every bus and train after it, the fare and who is paid, the arrival, and the arrival if you miss the first bus. Also Uber all the way, transit alone, and the planner's own list.

**Worked out on the page:** which stops beat which. One stop beats another when it is no later, no dearer and needs no more changes, and is better on at least one of the three. Prices are compared in whole dollars, the way the planner prints them. The curve of the Uber on the map is only a drawing.

**The planner's list follows stricter rules**, so a stop that nothing beats can still be missing from it. The planner asks for a fifth off the price of riding all the way and a 10-minute lead over transit alone. It treats two prices as equal when they are no further apart than 5% of what riding all the way costs, or a dollar if that is more; then the earlier stop wins, or within 3 minutes the one with fewer vehicles. The page says which rule left a stop out.

**Left out:** delays, surge pricing, Uber's cheaper Wait & Save, and the runners-up that the planner prints below its list. The planner also prices drives with their tolls and parking, plans park and ride and works back from a deadline; none of that is on this page.

## Record another evening

```bash
python demo/record.py 2027-01-12
```

It needs Python 3.8 or later and the network. Pick a day that every agency's timetable covers, and not today, because the planner leaves out rides it is too late to book. It stops when the planner warns of anything the page has no way to show: a timetable that has ended, a router that did not answer, a stop without a full fare.

Then run `python -m unittest tests.test_demo_page`. It names what has to follow the new day: the example in the main README, which is the same trip at 21:00, and the weekday and the number of stops in the page's own text. The stop names and counts in `test/page.test.mjs` and the 610 on the share picture have to follow too.

## Tests

```bash
cd demo
npm ci
npx playwright install chromium
npm test
```

They need Node 22 or later. `TEST_BROWSER=firefox` or `TEST_BROWSER=webkit` picks another engine once it is installed the same way; `TEST_BROWSER=chrome` or `TEST_BROWSER=msedge` uses the browser on the computer.

**On Windows, don't run them over and over.** When Chrome, Edge or Chromium starts with a new profile, it can try an empty Windows password, and Windows counts that as a failed sign-in. An account that locks after ten failures can lock after a few runs.

- **`test/expected.mjs`** is the reference. It works out from the recording what the page has to say about every stop, independently of the page's own code.
- **`test/page.test.mjs`** picks every stop at every departure time, 4,261 in all, and compares the price, arrival, steps, fares and verdict with the reference. It breaks seven things in the page one at a time to show that the comparison notices. Then it uses the page like a visitor: mouse, keyboard, touch, no scripts, no data, 320 to 2560 px wide, text at twice its size, contrast in dark and light, and the names and roles that a screen reader gets.
- **[`tests/test_demo_page.py`](../tests/test_demo_page.py)** runs with the rest of the Python tests. It checks that every recorded trip holds together, that the results for 21:00 are those of the example in the main README, that `record.py` writes down what the planner answers, and that the page credits each timetable as its licence asks.

[`demo.yml`](../.github/workflows/demo.yml) runs all of them, the browser tests in Chromium, Firefox and WebKit, on every push that changes the page or a file it quotes. It publishes from `main` only when all three pass. Each run also keeps pictures of the page as that browser draws it, for seven days; `node test/shots.mjs FOLDER` takes the same ones.
