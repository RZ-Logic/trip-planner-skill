"""The demo page (demo/). The recording holds together and agrees with the README, the recorder writes down what the
planner answers, and the page loads nothing from outside, credits its sources and links to things that exist.

Offline: a synthetic feed and a fixed clock. What the page does in a browser is tested in demo/test.
Run: python -m unittest tests.test_demo_page -v
"""
import os as _os
for _k in ("TOMTOM_API_KEY", "NLR_API_KEY", "ON511_API_KEY", "GOOGLE_PLACES_API_KEY"):
    _os.environ.pop(_k, None)   # offline tests never use the developer's real API keys
import atexit as _atexit
import shutil as _shutil
import tempfile as _tempfile
_TMP = _tempfile.mkdtemp(prefix="trip-planner-tests-")   # never the saved car or the cache in the home folder,
_atexit.register(_shutil.rmtree, _TMP, True)            # even when exported: set before any script is imported
_os.environ["TRIP_PLANNER_CONFIG"] = _os.path.join(_TMP, "config", "car.json")
_os.environ["TRIP_PLANNER_CACHE"] = _os.path.join(_TMP, "cache")
_os.environ.setdefault("TRIP_PLANNER_QUIET", "1")   # no progress lines on stderr (TRIP_PLANNER_QUIET=0 shows them)
import contextlib
import copy
import datetime as dt
import html
import io
import json
import os
import re
import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_engine import ROOT, make_feed, pin_clock, th  # noqa: E402

ROOT = Path(ROOT)
DEMO = ROOT / "demo"
sys.path.insert(0, str(DEMO))
import record  # noqa: E402

REPO = "https://github.com/RZ-Logic/trip-planner-skill"
SITE = "https://rz-logic.github.io/trip-planner-skill/"
PAGE = (DEMO / "index.html").read_text(encoding="utf-8")
SKILL = ROOT / "plugins" / "trip-planner" / "skills" / "trip-planner"
_CLOCK = pin_clock()


def setUpModule():
    _CLOCK.start()


def tearDownModule():
    _CLOCK.stop()


def read(*path):
    return ROOT.joinpath(*path).read_text(encoding="utf-8")


def words(markup):
    """What a visitor reads in a piece of HTML."""
    markup = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", markup)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", markup))).strip()


def recording(text):
    """data.js as a dict. It is one assignment of plain data, which this only reads if that is so."""
    body = text[text.index("window.RECORDED = ") + len("window.RECORDED = "):].rstrip().rstrip(";")
    return json.loads(re.sub(r"(?m)(^|\{|, )([a-z]+): ", r'\1"\2": ', body))


def boardings(data):
    """Every bus and train a plan can name, in the order the page numbers them."""
    out = []
    for route, path, to, off, arrives, *board in data["vehicles"]:
        agency, number, _, mode = data["routes"][route]
        for start, on, departs in zip(board[::3], board[1::3], board[2::3]):
            out.append({"agency": data["agencies"][agency], "route": number, "mode": mode, "path": path, "on": on,
                        "off": off, "from": data["names"][start], "departs": departs, "to": data["names"][to],
                        "arrives": arrives})
    return out


def plans(data, run):
    """The plans of one departure, with what the numbers stand for in place of the numbers."""
    rides = boardings(data)
    for stop, fare, book_by, arrives, missed, *legs in run["plans"]:
        name, agency, x, y, km, minutes, cents = data["stops"][stop]
        paid, *parts = data["fares"][fare]
        yield {"stop": data["names"][name], "agency": data["agencies"][agency], "x": x, "y": y, "km": km,
               "min": minutes, "ride": cents, "fare": paid, "cost": cents + paid, "book_by": book_by,
               "parts": [(data["agencies"][a], c) for a, c in parts], "arrives": arrives, "missed": missed,
               "legs": [rides[i] for i in legs]}


def hhmm(minutes):
    return "%02d:%02d" % (minutes // 60 % 24, minutes % 60)


class RecordedEvening(unittest.TestCase):
    """demo/data.js as it is in the repo."""

    @classmethod
    def setUpClass(cls):
        cls.data = recording((DEMO / "data.js").read_text(encoding="utf-8"))
        cls.evening = [(run, list(plans(cls.data, run))) for run in cls.data["runs"]]

    def test_every_trip_holds_together(self):
        pickup, platform, spare = self.data["allow"]
        for run, trips in self.evening:
            self.assertEqual(len(trips), len({(t["stop"], t["x"], t["y"]) for t in trips}), "a stop twice")
            self.assertTrue(len(trips) <= run["places"] <= run["stops"])
            for t in trips:
                with self.subTest(at=hhmm(run["at"]), stop=t["stop"]):
                    self.assertGreaterEqual(t["book_by"], run["at"])
                    # from booking to the first bus: the car, the ride, the walk over, and some minutes to spare
                    idle = t["legs"][0]["departs"] - t["book_by"] - pickup - t["min"] - platform - spare
                    self.assertIn(idle, range(-1, 6))
                    for before, after in zip(t["legs"], t["legs"][1:]):
                        self.assertLessEqual(before["arrives"], after["departs"])
                    for leg in t["legs"]:
                        self.assertLessEqual(leg["departs"], leg["arrives"])
                        self.assertLess(leg["on"], leg["off"])
                        self.assertLess(leg["off"], len(self.data["paths"][leg["path"]]) // 2)
                    self.assertLessEqual(t["legs"][-1]["arrives"], t["arrives"])
                    self.assertTrue(t["missed"] == 0 or t["missed"] >= t["arrives"])
                    self.assertAlmostEqual(t["fare"], sum(cents for _, cents in t["parts"]), delta=1)   # rounding
                    self.assertTrue({a for a, _ in t["parts"]} <= {leg["agency"] for leg in t["legs"]})

    def test_nothing_twice_and_nothing_unused(self):
        data = self.data
        for table in ("names", "agencies", "routes", "fares", "stops"):
            self.assertEqual(len(data[table]), len({json.dumps(row) for row in data[table]}), table)
        ways = [p for run in data["runs"] for p in run["plans"]]
        alone = [run["transit"] for run in data["runs"] if run["transit"]]
        self.assertEqual({p[0] for p in ways}, set(range(len(data["stops"]))))
        self.assertEqual({p[1] for p in ways} | {w[2] for w in alone}, set(range(len(data["fares"]))))
        self.assertEqual({i for p in ways for i in p[5:]} | {i for w in alone for i in w[3:]},
                         set(range(len(boardings(data)))))

    def test_nothing_beats_a_stop_on_the_planner_s_list(self):
        for run, trips in self.evening:
            shown = [(t["arrives"], round(t["cost"] / 100), len(t["legs"])) for t in trips]
            for i in run["list"]:
                better = [b for b in shown if b != shown[i] and all(x <= y for x, y in zip(b, shown[i]))]
                self.assertEqual(better, [], "%s %s" % (hhmm(run["at"]), trips[i]["stop"]))

    def test_same_answers_as_the_readme_example(self):
        example = read("README.md").split("$ python scripts/trip_hubs.py")[1].split("```")[0]
        day, time = re.search(r'--depart "(\S+) (\S+)"', example).groups()
        self.assertEqual(day, self.data["day"])
        run, trips = next((r, t) for r, t in self.evening if hhmm(r["at"]) == time)
        self.assertEqual([run["stops"], run["places"], len(trips)], [int(n) for n in re.search(
            r"(\d+) stops in range grouped into (\d+) hubs, (\d+) of them reach", example).groups()])
        arrives, km, price = re.search(r"ride all the way: arrive (\S+), ([\d.]+) km, .*?~(\d+) CAD", example).groups()
        self.assertEqual([hhmm(run["uber"][0]), "%.0f" % (run["uber"][1] / 100)], [arrives, price])
        self.assertIn("%.0f km away" % float(km), words(PAGE))
        leave, arrives, fare = re.search(r"leave by (\S+), arrive (\S+), transit fare ([\d.]+) CAD", example).groups()
        self.assertEqual([hhmm(t) for t in run["transit"][:2]] + [self.data["fares"][run["transit"][2]][0]],
                         [leave, arrives, round(float(fare) * 100)])
        listed = re.findall(r"(?m)^ \d\. (.+?)  \[(.+?)\]\n +ride ([\d.]+) km / (\d+) min .*?book by (\S+), "
                            r"board (\S+), ARRIVE (\S+)\n +transit fare ([\d.]+) CAD .*total ~(\d+) CAD$", example)
        self.assertEqual(len(listed), 3)
        for wanted, i in zip(listed, run["list"]):
            t = trips[i]
            self.assertEqual((record.tidy(wanted[0]),) + wanted[1:],
                             (t["stop"], t["agency"], "%g" % t["km"], str(t["min"]), hhmm(t["book_by"]),
                              hhmm(t["legs"][0]["departs"]), hhmm(t["arrives"]), "%.2f" % (t["fare"] / 100),
                              "%.0f" % (t["cost"] / 100)))
        said = re.findall(r'content="(\d+) stops where', PAGE) + re.findall(r"with (\d+) stops as dots", PAGE)
        self.assertEqual({int(n) for n in said}, {len(trips)})
        self.assertIn("It’s a %s night" % dt.date.fromisoformat(day).strftime("%A"), words(PAGE))

    def test_recorded_by_a_released_planner(self):
        self.assertIn("\n## %s (" % self.data["version"], read("CHANGELOG.md"))


class Recorder(unittest.TestCase):
    """demo/record.py."""

    def test_stop_names(self):
        for given, wanted in (
                ("Winston Churchill Blvd At Battleford Rd", "Winston Churchill Blvd at Battleford Rd"),
                ("Derry Rd. W. @ Ninth Line", "Derry Rd. W. at Ninth Line"),
                ("MAIN ST + ONTARIO ST", "Main St at Ontario St"),
                ("UNION STATION GO", "Union Station GO"),
                ("Burlington Go", "Burlington GO"),
                ("Trafalgar ParkAndRide  -  North", "Trafalgar Park & Ride, North")):
            self.assertEqual(record.tidy(given), wanted)
        for name in recording((DEMO / "data.js").read_text(encoding="utf-8"))["names"]:
            self.assertEqual(record.tidy(name), name)

    def test_map(self):
        x, y = record.on_map(*record.START[1:])
        north, east = record.on_map(record.START[1] + 1 / 110.574, record.START[2]), record.on_map(*record.END[1:])
        self.assertAlmostEqual(((north[0] - x) ** 2 + (north[1] - y) ** 2) ** 0.5, record.UNITS_PER_KM, delta=1)
        self.assertTrue(north[0] > x and north[1] < y, "north is up and to the right")
        for px, py in ((x, y), east):
            self.assertTrue(0 < px < record.WIDTH and 0 < py < record.HEIGHT)

    def test_lines_keep_their_bends_and_the_stops_in_use(self):
        line = [(0, 0), (100, 5), (200, 0), (300, 0), (400, 300), (500, 600), (600, 600)]
        self.assertEqual(record.simplify(line, {0, 6}), [0, 3, 5, 6])
        self.assertEqual(record.simplify(line, {1, 6}), [1, 3, 5, 6])     # nothing before the first stop in use
        self.assertEqual(record.simplify(line, {0, 2, 4, 6}), [0, 2, 3, 4, 5, 6])

    def recorded(self, fares=("Test Transit",), options=(), times=("21:00", "21:50")):
        """What record() makes of a small network, and what the planner answered for each time. Line 1 goes to the
        door, line 2 starts near the park and meets it on the way, but its last bus comes too late for that.
        `fares`: the agencies whose fare is known. `options`: more of the planner's own options."""
        stops = [("S", "PARK @ FIRST", 43.4990, -79.8570), ("K", "Kerr At Bell", 43.5200, -79.7700),
                 ("M", "Mid Go - North", 43.5550, -79.7400), ("H", "Hub + Second", 43.5300, -79.8000),
                 ("D", "Door Stop", 43.5930, -79.6450)]
        trips, rows = [], []
        for h in (21, 22, 23):
            if h < 23:
                trips.append(("1", "WK", "a%d" % h, "Door"))
                rows += [("a%d" % h, "%d:30:00" % h, "%d:30:00" % h, "H", 1, 0, 0),
                         ("a%d" % h, "%d:40:00" % h, "%d:41:00" % h, "M", 2, 0, 0),
                         ("a%d" % h, "%d:58:00" % h, "%d:58:00" % h, "D", 3, 0, 0)]
            trips.append(("2", "WK", "b%d" % h, "Mid"))
            rows += [("b%d" % h, "%d:18:00" % h, "%d:18:00" % h, "S", 1, 0, 0),
                     ("b%d" % h, "%d:26:00" % h, "%d:26:00" % h, "K", 2, 0, 0),
                     ("b%d" % h, "%d:36:00" % h, "%d:36:00" % h, "M", 3, 0, 0)]
        path = os.path.join(_tempfile.mkdtemp(dir=_TMP), "f.zip")
        make_feed(path, stops, trips, rows)
        region = copy.deepcopy(next(r for r in th.load_regions() if r["id"] == "gtha"))
        region.update(feeds=[], transfer_rules=[], park_and_ride=[], flat_fares={
            name: {"card": 3.1, "cash": 3.5, "currency": "CAD"} for name in fares})
        answers = []

        def run(day, time, networks):
            answers.append(th.plan(th.build_parser().parse_args([
                "--origin", "%f,%f" % record.START[1:], "--dest", "%f,%f" % record.END[1:], "--all",
                "--depart", "%s %s" % (day, time), "--feed", "t=" + path, "--region", "gtha", "--no-discover",
                "--routing", "estimate", *options])))
            return answers[-1], networks[-1]

        def reachable(hosts, timeout=6):
            return dict.fromkeys(hosts, "ok")

        quiet = io.StringIO()
        with mock.patch.object(th, "load_regions", return_value=[region]), \
                mock.patch.object(th, "check_network", side_effect=reachable), \
                mock.patch.object(th, "ride_toll_407", return_value={"toll": 5.0}), \
                mock.patch.object(th, "Network", th.Network), mock.patch.object(th, "osrm_table", th.osrm_table), \
                mock.patch.object(record, "TIMES", times), mock.patch.object(record, "run", run), \
                contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            return record.record("2026-10-15"), answers

    def test_writes_down_what_the_planner_answered(self):
        made, answers = self.recorded()
        out = Path(_TMP) / "data.js"
        record.write(made, out)
        data = recording(out.read_text(encoding="utf-8"))
        rides, seen = boardings(data), set()

        def legs_of(option):
            return [(record.tidy(r["from"]), r["depart"] // 60, record.tidy(r["to"]), r["arrive"] // 60)
                    for r in option["legs"] if r["type"] == "ride"]

        def same(legs):
            return [(leg["from"], leg["departs"], leg["to"], leg["arrives"]) for leg in legs]

        def points(path):
            steps, at = data["paths"][path], (0, 0)
            for step in zip(steps[::2], steps[1::2]):
                at = at[0] + step[0], at[1] + step[1]
                yield at

        places = {record.tidy(name): record.on_map(lat, lon) for name, lat, lon in (
            ("PARK @ FIRST", 43.4990, -79.8570), ("Kerr At Bell", 43.5200, -79.7700), ("Hub + Second", 43.5300, -79.8),
            ("Mid Go - North", 43.5550, -79.7400), ("Door Stop", 43.5930, -79.6450))}
        for run, answer, at in zip(data["runs"], answers, (21 * 60, 21 * 60 + 50)):
            whole, alone, options = answer["ride_all"], answer["transit_only"], answer["all_options"]
            self.assertEqual([run["at"], run["stops"], run["places"]],
                             [at, answer["stops_checked"], answer["hubs_checked"]])
            self.assertEqual(run["uber"], [whole["arrive"] // 60, round(whole["cost"] * 100), 565])   # 5.00 and 13% tax
            self.assertEqual(run["transit"][:2], [alone["leave_by"] // 60, alone["arrive"] // 60])
            self.assertEqual(data["fares"][run["transit"][2]][0], round(alone["transit_fare"] * 100))
            self.assertEqual(same(rides[i] for i in run["transit"][3:]), legs_of(alone))
            self.assertEqual([options[i] for i in run["list"]], answer["pareto"])
            got = list(plans(data, run))
            self.assertEqual(len(got), len(options))
            for t, o in zip(got, options):
                name = record.tidy(o["hub"])
                self.assertEqual([t["stop"], t["agency"], (t["x"], t["y"])], [name, "Test Transit", places[name]])
                self.assertEqual([t["km"], t["ride"], t["fare"], t["parts"]], [
                    o["ride_km"], round(o["ride_cost"] * 100), round(o["transit_fare"] * 100),
                    [(p["agency"], round(p["fare"] * 100)) for p in o["fare_parts"]]])
                self.assertEqual([t["book_by"], t["arrives"], t["missed"]], [
                    o["book_by"] // 60, o["arrive"] // 60, o["backup"]["arrive"] // 60 if o["backup"] else 0])
                self.assertEqual(same(t["legs"]), legs_of(o))
                for leg in t["legs"]:   # the line on the map runs from where you get on to where you get off
                    line = list(points(leg["path"]))
                    self.assertEqual([line[leg["on"]], line[leg["off"]]], [places[leg["from"]], places[leg["to"]]])
                seen.add((len(t["legs"]), t["missed"] > 0))
        # with a change and without, with a later bus to fall back on and without
        self.assertEqual(seen, {(1, True), (1, False), (2, True), (2, False)})

    def test_stops_without_a_known_fare_are_refused(self):
        with self.assertRaisesRegex(SystemExit, "21:00: a stop is missing or has no full fare"):
            self.recorded(fares=())

    def test_a_warning_that_something_is_missing_stops_it(self):
        with self.assertRaisesRegex(SystemExit, "21:00: the page has no way to show .*\n- feed u failed to load"):
            self.recorded(options=("--feed", "u=" + os.path.join(_TMP, "missing.zip")))
        with mock.patch.object(th, "osrm_table", side_effect=OSError("refused")), \
                self.assertRaisesRegex(SystemExit, r"driving times are estimates \(OSRM unavailable: refused\)"):
            self.recorded(options=("--routing", "auto"))

    def test_an_hour_without_transit_alone(self):
        made, answers = self.recorded(times=("22:14",))
        self.assertIsNone(answers[0]["transit_only"])
        self.assertIsNone(made["runs"][0]["transit"])
        self.assertEqual(len(made["runs"][0]["plans"]), len(answers[0]["all_options"]))
        self.assertTrue(made["runs"][0]["plans"])
        for known in record.SHOWN:   # as the planner words them
            self.assertIn(known, (SKILL / "scripts" / "trip_hubs.py").read_text(encoding="utf-8"))


class Page(unittest.TestCase):
    """demo/index.html, read as text."""

    def test_asks_for_nothing_outside(self):
        self.assertIn('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src '
                      '\'unsafe-inline\'; script-src \'self\' \'unsafe-inline\'; img-src data:; base-uri \'none\'; '
                      'form-action \'none\'">', PAGE)
        self.assertEqual(re.findall(r"""\b(?:src|srcset|poster|action|data)=["']([^"']*)""", PAGE), ["data.js"])
        for rel, address in re.findall(r'<link rel="(\w+)" href="([^"]*)"', PAGE):
            self.assertTrue(rel == "canonical" or (rel == "icon" and address.startswith("data:image/svg+xml,")), rel)
        for word in ("@import", "url(", "fetch(", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "import(",
                     "localStorage", "sessionStorage", "indexedDB", "document.cookie"):
            self.assertNotIn(word, PAGE)

    def test_links_lead_somewhere(self):
        demo_readme, repo = (DEMO / "README.md").read_text(encoding="utf-8"), re.escape(REPO)

        def headings(path):
            return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-")
                    for h in re.findall(r"(?m)^#+ (.+)$", read(path))}

        links = re.findall(r'href="%s([^"]*)"' % repo, PAGE) + re.findall(r"\(%s([^)]*)\)" % repo, demo_readme)
        self.assertGreater(len(links), 6)
        for link in links:
            with self.subTest(link=link):
                path, _, anchor = link.partition("#")
                place = re.fullmatch(r"/(?:tree|blob)/main/(.+)", path).group(1) if path else "README.md"
                self.assertTrue((ROOT / place).exists())
                if anchor:
                    self.assertIn(anchor, headings(place))
        for link in re.findall(r"\]\((?!http)([^)#]+)", demo_readme):
            self.assertTrue((DEMO / link).exists(), link)

    def test_credits_every_source_as_its_licence_asks(self):
        credits = words(PAGE[PAGE.index('<p class="credits">'):PAGE.index("</main>")])
        self.assertIn("© OpenStreetMap contributors", credits)
        notice = (SKILL / "NOTICE").read_text(encoding="utf-8")
        for agency in recording((DEMO / "data.js").read_text(encoding="utf-8"))["agencies"]:
            entries = re.findall(r"(?m)^(.+) \((?:[^()]* and )?%s(?: and [^()]*)?\).*\n((?:  .*\n)+)"
                                 % re.escape(agency), notice)
            self.assertTrue(entries, agency)
            for owner, entry in entries:
                asked = re.search(r"  Attribution: (.+)", entry)
                self.assertIn(asked.group(1) if asked else owner, credits)
                if "CC BY 4.0" in entry:
                    self.assertIn("%s: %s open data, adapted, CC BY 4.0" % (agency, owner), credits)

    def test_says_what_the_docs_say(self):
        sources, text = (SKILL / "references" / "sources.md").read_text(encoding="utf-8"), words(PAGE)
        sources = re.sub(r"\s+", " ", sources)
        self.assertIn("The version of 2024-02-22 is the last one found with base, per-km and per-minute rates", sources)
        self.assertIn("worked out from its Ontario rate card of February 2024, the last one found", text)
        self.assertRegex(sources, r"checked 2027-01-01 on 13 routes .*ran 0\.87x to 1\.24x of it")
        self.assertIn("On 1 January 2027 Uber’s own averages for 13 routes around Toronto ran from 13% below these "
                      "estimates to 24% above.", text)
        self.assertIn('"mixed modes" offered two plans, a Lyft ride to the Bronte Rd @ Hwy 407 Park & Ride then the '
                      'GO 47, and a Lyft ride to Trafalgar Rd then the GO 40C.', sources)
        self.assertIn("2026-10-12 on the phone apps (Milton Community Park to Square One, weekday 21:00)", sources)
        commands = re.findall(r"/plugin [^<\n]+", PAGE)
        self.assertEqual(len(commands), 2)
        for line in commands:
            self.assertIn("`%s`" % line, read("README.md"))

    def test_same_map_as_the_recorder(self):
        self.assertIn("const MAP = { wide: %d, high: %d, metre: %s }" % (
            record.WIDTH, record.HEIGHT, ("%g" % (record.UNITS_PER_KM / 1000)).lstrip("0")), PAGE)
        self.assertIn('<svg viewBox="0 0 %d %d"' % (record.WIDTH, record.HEIGHT), PAGE)
        self.assertIn("aspect-ratio: %d / %d" % (record.WIDTH, record.HEIGHT), PAGE)

    def test_shared_as_a_picture(self):
        kind, _, _, width, height = struct.unpack(">8sI4sII", (DEMO / "share.png").read_bytes()[:24])
        self.assertEqual(kind, b"\x89PNG\r\n\x1a\n")
        found = dict(re.findall(r'<meta property="og:([\w:]+)" content="([^"]*)"', PAGE))
        self.assertEqual([found["image:width"], found["image:height"]], [str(width), str(height)])
        self.assertEqual([found["url"], found["image"]], [SITE, SITE + "share.png"])
        self.assertIn('<link rel="canonical" href="%s">' % SITE, PAGE)
        self.assertIn(SITE, read("README.md"))


if __name__ == "__main__":
    unittest.main()
