"""Tests for trips that end with a ride: evening trips to a place whose local buses have stopped, which stop to get
off at, what the last ride costs and when it starts, which plans are listed, and the lines printed around them.

Offline: synthetic feeds, every network call mocked, a fixed clock.
Run: PYTHONPATH=tools/ci TRIP_PLANNER_NO_NETWORK=1 python -m unittest tests.test_evening_trips -v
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
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_engine import hms, make_feed, pin_clock, th  # noqa: E402  (test_engine adds the scripts folder)
from test_regressions import add_files  # noqa: E402

DAY = "2026-10-15"   # a Thursday
_LOAD_FEED = th.load_feed
LON = -79.8000
HOME, DOOR = 43.3000, 43.5300   # latitudes: where the trips start, and a door 26 km north
_PATCHES = [pin_clock(),
            mock.patch.object(th, "ride_toll_407", return_value=None),   # the 407 check is tested in test_ride_fees.py
            mock.patch.object(th, "check_network", side_effect=lambda hosts, timeout=6: {h: "ok" for h in hosts})]


def setUpModule():
    for p in _PATCHES:
        p.start()


def tearDownModule():
    for p in reversed(_PATCHES):
        p.stop()


def feed(stops, buses, fares=None, modes=None):
    """A GTFS file. stops: {name: latitude or (latitude, longitude)}; buses: (route, [(stop, "HH:MM"), ...]), one
    vehicle each (a third item, 1: nobody can board there); fares: {route: price} (a route left out: no fare data);
    modes: {route: GTFS route type}, a bus when left out."""
    p = os.path.join(tempfile.mkdtemp(dir=_TMP), "f.zip")
    trips, times = [], []
    for n, (route, calls) in enumerate(buses):
        trips.append((route, "WK", "%s-%d" % (route, n), calls[-1][0]))
        times += [("%s-%d" % (route, n), c[1] + ":00", c[1] + ":00", c[0], k, c[2] if len(c) > 2 else 0, 0)
                  for k, c in enumerate(calls, 1)]
    make_feed(p, [(s, s) + (at if isinstance(at, tuple) else (at, LON)) for s, at in stops.items()], trips, times,
              modes=modes)
    if fares:
        add_files(p, {"fare_attributes.txt": "fare_id,price,currency_type,payment_method,transfers\n" + "".join(
            "%s,%.2f,CAD,0,0\n" % f for f in sorted(fares.items())),
            "fare_rules.txt": "fare_id,route_id\n" + "".join("%s,%s\n" % (r, r) for r in sorted(fares))})
    return p


def run(path, origin, dest, *args, regions=None, text=False):
    """The planner's JSON result (or its text). origin and dest: a latitude or (latitude, longitude)."""
    o, d = ("%.5f,%.5f" % (x if isinstance(x, tuple) else (x, LON)) for x in (origin, dest))
    out = io.StringIO()
    argv = ["--origin", o, "--dest", d, "--feed", "t=" + path, "--no-discover", "--routing", "estimate"] + list(args)
    with mock.patch.object(th, "load_regions", return_value=regions or []), \
            redirect_stdout(out), redirect_stderr(io.StringIO()):
        th.main(argv + ([] if text else ["--json"]))
    return out.getvalue() if text else json.loads(out.getvalue())


def depart(t, day=DAY):
    return ["--depart", "%s %s" % (day, t)]


def arrive_by(t, day=DAY):
    return ["--arrive-by", "%s %s" % (day, t)]


def from_stops(res):
    """Where the last ride starts, per listed plan."""
    return [o["final_ride"]["from"] for o in res["finish_with_ride"]]


def warned(res, *words):
    """The first warning that holds every one of `words`, or None."""
    return next((w for w in res["warnings"] if all(x in w for x in words)), None)


def note(text):
    return next((ln for ln in text.splitlines() if ln.startswith("NOTE  no ")), None)


# ------------------------------------------------------------------------- evening trips: the local bus has stopped
TOWN = {"Start": 43.3010, "Junction": 43.5000, "Door St": 43.5290}   # Junction: 3.3 km short of the door
COACHES = [("C", [("Start", "22:15"), ("Junction", "22:45")]), ("C", [("Start", "23:15"), ("Junction", "23:45")])]
LAST_LOCAL = ("L", [("Junction", "22:05"), ("Door St", "22:12")])     # nobody who leaves at 22:00 can be on it


class LocalBusesHaveStopped(unittest.TestCase):
    """A stop near the door whose last bus is gone before anybody can be on it is no way to reach the door."""

    def test_the_last_part_by_ride_is_offered_without_asking(self):
        res = run(feed(TOWN, COACHES + [LAST_LOCAL]), HOME, DOOR, *depart("22:00"))
        self.assertIsNone(res["transit_only"])
        self.assertEqual(from_stops(res)[:1], ["Junction"])
        o = res["finish_with_ride"][0]
        self.assertTrue(hms(22, 45) < o["arrive"] < hms(23, 15), th.fmt_t(o["arrive"]))
        self.assertLess(o["total_ride_cost"], 0.4 * res["ride_all"]["cost"])

    def test_the_same_with_a_deadline(self):
        res = run(feed(TOWN, COACHES + [LAST_LOCAL]), HOME, DOOR, *arrive_by("23:30"), "--max-hours", "1.5")
        self.assertIsNone(res["transit_only"])
        self.assertEqual(from_stops(res)[:1], ["Junction"])
        self.assertLessEqual(res["finish_with_ride"][0]["arrive"], hms(23, 27))

    def test_a_connection_that_leaves_before_anybody_can_be_at_the_stop(self):
        # the :02 coach would catch the last local at :25, but the walk to it and the spare minutes end at :05
        for h, when in ((22, depart("22:00")), (12, arrive_by("13:30", "2026-10-12"))):   # the clock says 12:00 then
            buses = [("C", [("Start", "%d:02" % h), ("Junction", "%d:20" % h)]),
                     ("C", [("Start", "%d:15" % h), ("Junction", "%d:45" % h)]),
                     ("L", [("Junction", "%d:25" % h), ("Door St", "%d:32" % h)])]
            res = run(feed(TOWN, buses), HOME, DOOR, *when)
            self.assertIsNone(res["transit_only"])
            self.assertEqual([th.fmt_t(o["board"]) for o in res["finish_with_ride"]], ["%d:15" % h])

    def test_a_hub_that_costs_nearly_the_whole_ride_does_not_count_as_a_way_to_the_door(self):
        # a bus to the door leaves a stop 18 km out at 23:10: the ride there saves too little to be listed
        late = ("N", [("Far side", "23:10"), ("Door St", "23:25")])
        res = run(feed(dict(TOWN, **{"Far side": 43.4700}), COACHES + [LAST_LOCAL, late]), HOME, DOOR,
                  *depart("22:00"))
        self.assertEqual(res["pareto"], [])
        self.assertEqual(from_stops(res)[:1], ["Junction"])
        # the same from a stop close by whose bus costs 32: about 44 of the 48 for riding all the way
        late = ("N", [("Near side", "23:10"), ("Door St", "23:40")])
        res = run(feed(dict(TOWN, **{"Near side": 43.3300}), COACHES + [LAST_LOCAL, late],
                       {"C": 5.0, "N": 32.0}), HOME, DOOR, *depart("22:00"))
        self.assertEqual(res["pareto"], [])
        self.assertEqual(from_stops(res)[:1], ["Junction"])

    def test_when_no_hub_is_cheap_enough_after_all_the_option_is_named(self):
        # two late buses to the door: one costs 30, so it saves too little; the other's fare is unknown, so it counts
        # as 30 as well. Before the fares are compared, that one looks like a plan to the door
        stops = {"One": (43.3300, LON - 0.0300), "Two": (43.3300, LON + 0.0300), "Door St": 43.5290}
        buses = [("N", [("One", "23:10"), ("Door St", "23:40")]), ("M", [("Two", "23:12"), ("Door St", "23:44")])]
        res = run(feed(stops, buses, {"N": 30.0}), HOME, DOOR, *depart("22:00"))
        self.assertEqual((res["pareto"], res["others"], res["transit_only"]), ([], [], None))
        self.assertIsNotNone(warned(res, "--final-ride on"))
        res = run(feed(stops, buses, {"N": 30.0}), HOME, DOOR, *depart("22:00"), "--final-ride", "off")
        self.assertIsNone(warned(res, "--final-ride on"))

    def test_the_warning_points_to_the_plans_that_work(self):
        res = run(feed(TOWN, COACHES + [LAST_LOCAL]), HOME, DOOR, *depart("22:00"))
        w = warned(res, "Transit only does not work at this hour")
        self.assertIn("FINISH WITH A RIDE", w)
        self.assertNotIn("--max-hours", w)
        self.assertIsNone(warned(res, "no hub within"))

    def test_guard_off_means_off(self):
        res = run(feed(TOWN, COACHES + [LAST_LOCAL]), HOME, DOOR, *depart("22:00"), "--final-ride", "off")
        self.assertEqual(res["finish_with_ride"], [])
        self.assertIsNone(res["finish_info"])
        self.assertIn("--max-hours", warned(res, "Transit only does not work at this hour"))

    def test_guard_a_trip_with_a_bus_to_the_door_is_planned_once_and_stays_quiet(self):
        through = [("C", [("Start", "%02d:15" % h), ("Junction", "%02d:45" % h), ("Door St", "%02d:52" % h)])
                   for h in (21, 22, 23)]
        for when in (depart("22:00"), arrive_by("23:30")):
            with mock.patch.object(th, "ProfileScan", side_effect=th.ProfileScan) as scans, \
                    mock.patch.object(th, "load_feed", side_effect=th.load_feed) as loads:
                res = run(feed(TOWN, through), HOME, DOOR, *when)
            self.assertEqual((scans.call_count, loads.call_count), (1, 1))
            self.assertIsNotNone(res["transit_only"])
            self.assertEqual((res["finish_with_ride"], res["finish_info"]), ([], None))
            self.assertEqual([w for w in res["warnings"] if "ride" in w or "widened" in w], [])

    def test_each_feed_is_loaded_once_when_the_ride_comes_on(self):
        with mock.patch.object(th, "load_feed", side_effect=th.load_feed) as loads:
            res = run(feed(TOWN, COACHES + [LAST_LOCAL]), HOME, DOOR, *depart("22:00"))
        self.assertTrue(res["finish_with_ride"])
        self.assertEqual(loads.call_count, 1)
        self.assertEqual(len(res["warnings"]), len(set(res["warnings"])))


class LongWalkAtTheEnd(unittest.TestCase):
    """The walk to the door had to be stretched past --dest-walk-m: a ride for the last part is offered as well."""
    STOPS = dict(TOWN, **{"Edge": 43.5100})   # 2.2 km from the door
    TO_EDGE = [("C", [("Start", "%d:15" % h), ("Junction", "%d:45" % h), ("Edge", "%d:50" % h)]) for h in (22, 23)]

    def test_no_stop_near_the_door(self):
        res = run(feed(self.STOPS, self.TO_EDGE), HOME, DOOR, *depart("22:00"))
        to = res["transit_only"]
        self.assertGreater(to["legs"][-1]["seconds"], 25 * 60)                # the long walk, as before
        self.assertEqual(from_stops(res), ["Junction"])                        # as cheap as from Edge, and sooner
        self.assertLess(res["finish_with_ride"][0]["arrive"], to["arrive"] - 600)

    def test_the_stop_near_the_door_has_no_bus_left(self):
        res = run(feed(self.STOPS, self.TO_EDGE + [LAST_LOCAL]), HOME, DOOR, *depart("22:00"))
        self.assertEqual(res["transit_only"]["legs"][-2]["to"], "Edge")        # a walk of 2.2 km: 3 km are allowed
        self.assertIsNotNone(warned(res, "1500 m", "widened to 3000 m"))
        self.assertEqual(from_stops(res), ["Junction"])

    def test_a_rail_station_just_past_the_ride_radius_is_a_way_to_the_door(self):
        # the ride radius is 17.9 km here; rail stations count as hubs up to 1.3 times as far, bus stops do not
        stops = {"Start": 43.3010, "Station": 43.4660, "Edge": 43.5100, "Door St": 43.5290}
        buses = [("L", [("Start", "22:15"), ("Edge", "23:20")]), ("R", [("Station", "22:50"), ("Door St", "23:00")]),
                 ("R", [("Station", "23:20"), ("Door St", "23:30")])]
        for mode, listed in ((2, True), (3, False)):
            res = run(feed(stops, buses, modes={"R": mode}), HOME, DOOR, *depart("22:00"))
            self.assertEqual([o["hub"] for o in res["pareto"]], ["Station"] if listed else [], mode)
            w = warned(res, "widened")
            if listed:
                self.assertIsNone(w)
            else:
                self.assertTrue(w.startswith("no plan worth listing gets to the stops within 1500 m"), w)

    def test_guard_off_means_off(self):
        res = run(feed(self.STOPS, self.TO_EDGE), HOME, DOOR, *depart("22:00"), "--final-ride", "off")
        self.assertIsNotNone(res["transit_only"])
        self.assertEqual((res["finish_with_ride"], res["finish_info"]), ([], None))

# ------------------------------------------------------------------------------ which stops are tried to get off at
class WhereToGetOff(unittest.TestCase):
    """43.3 to 44.0 (about 78 km): the planner tries five stops within 25 km of the door."""
    FAR = 44.0000

    def drops(self, res):
        return [d["name"] for d in res["finish_info"]["drop_points"]]

    def test_stops_whose_last_bus_is_gone_are_not_tried(self):
        gone = {"Gone %d" % k: 43.9880 - 0.01 * k for k in range(6)}           # 1.3 to 7 km from the door
        stops = dict({"Start": 43.3010, "Depot": 43.8400, "Short": 43.9300}, **gone)
        buses = [("G", [("Depot", "20:10")] + [(g, "20:%d" % (20 + k)) for k, g in enumerate(reversed(sorted(gone)))]),
                 ("K", [("Start", "20:15"), ("Depot", "21:15"), ("Short", "21:20")])]
        res = run(feed(stops, buses), HOME, self.FAR, *depart("20:00"))
        self.assertEqual(sorted(self.drops(res)), ["Depot", "Short"])
        self.assertEqual(from_stops(res), ["Short"])

    def test_stops_behind_a_change_nobody_can_make_are_not_tried(self):
        out = {"Out %d" % k: 43.9880 - 0.01 * k for k in range(6)}
        stops = dict({"Start": 43.3010, "Depot": 43.8400, "Short": 43.9300}, **out)
        coach = ("K", [("Start", "18:15"), ("Depot", "19:15"), ("Short", "19:25")])
        for first in (("Depot", "19:16"), ("Depot", "19:40", 1)):              # a minute to change; nobody may board
            buses = [coach, ("G", [("Start", "18:01"), first] + [(x, "19:%d" % (42 + k)) for k, x in enumerate(
                reversed(sorted(out)))])]
            res = run(feed(stops, buses), HOME, self.FAR, *depart("18:00"))
            self.assertEqual(sorted(self.drops(res)), ["Depot", "Short"])

    def test_the_stops_in_town_after_the_motorway_count(self):
        # the coach's first stop after the motorway is 11 km out, its last one 5.6 km; a slow local serves the rest
        slow = {"Local %d" % k: 43.9700 + 0.004 * k for k in range(5)}         # all nearer than the coach's last stop
        stops = dict({"Start": 43.3010, "Exit": 43.9000, "Mid": 43.9250, "Town": 43.9500}, **slow)
        buses = [("K", [("Start", "%d:15" % h), ("Exit", "%d:15" % (h + 1)), ("Mid", "%d:19" % (h + 1)),
                        ("Town", "%d:22" % (h + 1))]) for h in (18, 19)]
        buses += [("L", [("Exit", "21:30")] + [(x, "21:%d" % (40 + k)) for k, x in enumerate(sorted(slow))])]
        res = run(feed(stops, buses), HOME, self.FAR, *depart("18:00"))
        self.assertIn("Town", self.drops(res))
        self.assertIn("Town", from_stops(res))
        self.assertLess(min(o["arrive"] for o in res["finish_with_ride"]), hms(20, 0))

    def test_guard_a_slow_tour_of_the_town_for_half_a_kilometre_does_not_count(self):
        # the coach stops 11.6 km out, then crosses the town to one 11.1 km out, 20 minutes later; a local bus after
        # that serves five nearer stops
        slow = {"Local %d" % k: 43.9700 + 0.004 * k for k in range(5)}
        stops = dict({"Start": 43.3010, "Exit": (43.9000, LON - 0.04), "Town": (43.9050, LON + 0.04)}, **slow)
        buses = [("K", [("Start", "18:15"), ("Exit", "19:15"), ("Town", "19:35")]),
                 ("L", [("Exit", "21:30")] + [(x, "21:%d" % (40 + k)) for k, x in enumerate(sorted(slow))])]
        res = run(feed(stops, buses), HOME, self.FAR, *depart("18:00"))
        self.assertIn("Exit", from_stops(res))

    def test_the_line_that_comes_nearest_is_tried_even_with_one_vehicle(self):
        # five busy coach lines stop 15 km out or more, one quiet line stops 4.4 km out, two local stops are nearer
        stops = {"Start": 43.3010, "Quiet": 43.9600, "Local A": 43.9850, "Local B": 43.9730}
        buses = [("Q", [("Start", "18:20"), ("Quiet", "19:25")]), ("L", [("Quiet", "20:40"), ("Local B", "20:46"),
                                                                         ("Local A", "20:49")])]
        for k in range(5):
            stops["Busy %d" % k] = (43.8600, LON - 0.03 * k)
            buses += [("B%d" % k, [("Start", "%d:%d" % (h, 10 + k)), ("Busy %d" % k, "%d:%d" % (h + 1, 10 + k))])
                      for h in (18, 19, 20)]
        res = run(feed(stops, buses), HOME, self.FAR, *depart("18:00"))
        self.assertIn("Quiet", self.drops(res))
        self.assertIn("Quiet", from_stops(res))

    def test_with_a_deadline_stops_reached_too_late_are_not_tried(self):
        late = {"Late %d" % k: 43.9880 - 0.01 * k for k in range(6)}
        stops = dict({"Start": 43.3010, "Depot": 43.8400, "Short": 43.9300}, **late)
        buses = [("K", [("Start", "18:15"), ("Depot", "19:15"), ("Short", "19:20")]),
                 ("G", [("Depot", "19:50")] + [(g, "19:%d" % (52 + k)) for k, g in enumerate(reversed(sorted(late)))])]
        res = run(feed(stops, buses), HOME, self.FAR, *arrive_by("20:00"))
        self.assertEqual(sorted(self.drops(res)), ["Depot", "Short"])
        self.assertEqual(from_stops(res), ["Short"])


# ------------------------------------------------------------------- the last ride starts where you get off
def region(areas, rated=True):
    """A made-up region around the synthetic stops. areas: (name, latitude, uber, more); rated: a published rate card
    covers everything south of 43.97."""
    r = {"id": "test", "name": "Test", "timezone": "America/Toronto", "feeds": [], "currency": "USD",
         "bbox": {"min_lat": 43.0, "max_lat": 44.5, "min_lon": -80.5, "max_lon": -79.0},
         "ride_areas": [dict({"name": n, "lat": lat, "lon": LON, "radius_km": 4, "uber": uber,
                              "service": "%s service" % n}, **more) for n, lat, uber, more in areas]}
    if rated:
        r["ride_pricing_areas"] = [{"name": "Rated", "boxes": [{"min_lat": 43.0, "max_lat": 43.97, "min_lon": -80.5,
                                                                "max_lon": -79.0}],
                                    "pricing": dict(th.DEFAULT_PRICING, label="Rated card", per_km=2.0)}]
    return r


TAXI = {"taxis": [{"name": "Lake Taxi", "phone": "555-0100", "note": "until 22:00"}],
        "taxi_rate": {"base": 50.0, "per_km": 1.0}}
PLAIN = ["--traffic-factor", "1.0", "--pickup-wait-min", "6", "--min-saving", "0"]


class TheLastRideStartsAtTheStop(unittest.TestCase):
    """The place where the last ride starts decides what can come, when, and at what price. Stop at 43.90, door at
    43.99 (10 km on)."""
    STOP, DEST = 43.9000, 43.9900

    def plan(self, areas, *more, rated=True, text=False):
        p = feed({"Start": 43.3010, "Town stop": self.STOP}, [("K", [("Start", "06:30"), ("Town stop", "08:30")])])
        return run(p, HOME, self.DEST, *depart("06:00"), *PLAIN, *more, regions=[region(areas, rated)], text=text)

    def wait_min(self, res):
        o = res["finish_with_ride"][0]
        return (o["arrive"] - o["legs"][-1]["seconds"] - hms(8, 30) - th.PLATFORM_S) / 60.0

    def test_no_ride_hail_where_you_get_off(self):
        res = self.plan([("Stop Town", self.STOP, "no", TAXI), ("Beach", self.DEST, "yes", {})])
        fr = res["finish_with_ride"][0]["final_ride"]
        self.assertEqual((fr["service"], fr["uber"], fr["prebook"]), ("Stop Town service", None, True))
        self.assertAlmostEqual(self.wait_min(res), 30, delta=0.1)
        self.assertAlmostEqual(fr["cost"], 50.0 + fr["km"], delta=0.1)
        w = warned(res, "no ride-hail near Stop Town")
        self.assertIn("Lake Taxi 555-0100", w)
        self.assertIsNone(warned(res, "no ride back"))

    def test_sparse_where_you_get_off(self):
        res = self.plan([("Stop Town", self.STOP, "sparse", {}), ("Beach", self.DEST, "yes", {})])
        fr = res["finish_with_ride"][0]["final_ride"]
        self.assertEqual((fr["service"], fr["prebook"], bool(fr["uber"])), ("Stop Town service", True, True))
        self.assertIsNotNone(warned(res, "near Stop Town is sparse"))

    def test_sparse_at_the_door_only(self):
        res = self.plan([("Stop Town", self.STOP, "yes", {}), ("Beach", self.DEST, "sparse", {})])
        self.assertFalse(res["finish_with_ride"][0]["final_ride"]["prebook"])
        self.assertIsNone(warned(res, "ride-hail near"))                       # the ride there is no problem
        w = warned(res, "ride back")
        self.assertIn("ride-hail can take you to Beach, but it is sparse there", w)
        self.assertTrue(w.endswith("arrange the ride back before you go. No taxi is listed for it."), w)
        res = self.plan([("Stop Town", self.STOP, "yes", {}), ("Beach", self.DEST, "sparse", TAXI)])
        self.assertIn("Taxis listed: Lake Taxi 555-0100 (until 22:00).", warned(res, "ride back"))

    def test_ride_hail_where_you_get_off_goes_to_a_place_without(self):
        for areas in ([("Stop Town", self.STOP, "yes", {}), ("Beach", self.DEST, "no", TAXI)],
                      [("Beach", self.DEST, "no", TAXI)]):          # not listed, but inside the published rate card
            res = self.plan(areas)
            fr = res["finish_with_ride"][0]["final_ride"]
            self.assertEqual((fr["priced_with"], bool(fr["uber"]), fr["prebook"]), ("Rated card", True, False))
            self.assertAlmostEqual(self.wait_min(res), 6, delta=0.1)
            w = warned(res, "no ride back")
            self.assertIn("Beach", w)
            self.assertIn("Lake Taxi 555-0100 (until 22:00)", w)
            self.assertIsNone(warned(res, "there is no ride-hail near"))

    def test_the_taxis_are_listed_once(self):
        # two listed plans: an early one from a town with ride-hail, and a cheaper one from a stop no area or rate
        # covers, where the taxi of the destination has to come
        beach = ("Beach", self.DEST, "no", TAXI)
        p = feed({"Start": 43.3010, "Town stop": 43.6000, "Near stop": 43.9500},
                 [("K", [("Start", "06:30"), ("Town stop", "07:10")]),
                  ("M", [("Start", "07:30"), ("Near stop", "10:30")])])
        res = run(p, HOME, self.DEST, *depart("06:00"), *PLAIN,
                  regions=[region([("Stop Town", 43.6000, "yes", {}), beach], rated=False)])
        self.assertEqual(from_stops(res), ["Town stop", "Near stop"])
        self.assertIn("Lake Taxi 555-0100", warned(res, "there is no ride-hail near Beach"))
        self.assertTrue(warned(res, "no ride back").endswith("arrange it before you go."))

    def test_guard_a_taxi_stays_a_taxi(self):
        beach = ("Beach", self.DEST, "no", TAXI)
        for areas, rated in (([("Stop Town", self.STOP, "sparse", {}), beach], True),   # sparse: the local taxi's rate
                             ([beach], False)):                                           # nothing known: the same
            res = self.plan(areas, rated=rated)
            fr = res["finish_with_ride"][0]["final_ride"]
            self.assertEqual((fr["service"], fr["uber"]), ("Beach service", None))
            self.assertAlmostEqual(self.wait_min(res), 30, delta=0.1)
            self.assertAlmostEqual(fr["cost"], 50.0 + fr["km"], delta=0.1)
            self.assertIsNotNone(warned(res, "there is no ride-hail near Beach"))
            self.assertIsNone(warned(res, "no ride back"))

    def test_the_header_names_the_place_the_ride_starts_from(self):
        text = self.plan([("Stop Town", self.STOP, "no", TAXI), ("Beach", self.DEST, "yes", {})], text=True)
        self.assertIn("    near Stop Town: Stop Town service. Taxis: Lake Taxi 555-0100", text)
        self.assertNotIn("near Beach", text)

    def test_only_the_places_of_listed_plans_are_described(self):
        # a second stop, in a town without ride-hail, whose only bus comes three hours later: tried, not listed
        p = feed({"Start": 43.3010, "Town stop": self.STOP, "Far stop": 43.8000},
                 [("K", [("Start", "06:30"), ("Town stop", "08:30")]),
                  ("M", [("Start", "09:00"), ("Far stop", "11:30")])])
        res = run(p, HOME, self.DEST, *depart("06:00"), *PLAIN, regions=[region(
            [("Stop Town", self.STOP, "yes", {}), ("Far Town", 43.8000, "no", TAXI)])])
        self.assertIn("Far stop", [d["name"] for d in res["finish_info"]["drop_points"]])
        self.assertEqual(from_stops(res), ["Town stop"])
        self.assertIsNone(warned(res, "Far Town"))


# ------------------------------------------------------------- what the plans cost: both rides and the fare
class RideAndFareTogether(unittest.TestCase):
    """Two coaches from the origin to stops near 44.00. Riding all the way costs about 141 (128 km)."""
    FAR = 44.0000
    STOPS = {"Start": 43.3010, "Stop A": 43.9500, "Stop B": (43.9450, -79.8700)}
    A = ("A", [("Start", "10:10"), ("Stop A", "11:10")])
    B = ("B", [("Start", "10:10"), ("Stop B", "11:12")])

    def plan(self, buses, fares, *more, origin=HOME, when=depart("09:30"), **kw):
        return run(feed(self.STOPS, buses, fares), origin, self.FAR, *when, "--traffic-factor", "1.0", *more, **kw)

    def test_the_cheaper_plan_with_the_fare_included_is_listed(self):
        res = self.plan([self.A, self.B], {"A": 29.99, "B": 5.00})
        self.assertEqual(from_stops(res), ["Stop A", "Stop B"])
        a, b = res["finish_with_ride"]
        self.assertLess(a["total_ride_cost"], b["total_ride_cost"])           # on the rides alone A wins twice
        self.assertLess(b["total_ride_cost"] + 5.00, a["total_ride_cost"] + 29.99)

    def test_on_foot_every_first_stop_is_compared(self):
        # a cheap bus and a dear coach, from two stops in walking distance, meet the same last bus; the coach leaves
        # later, which is no reason to hide the bus that gets there at the same time for less
        stops = {"Bus stop": 43.3010, "Coach stop": 43.3020, "Mid": 43.6000, "Town": 43.9500}
        buses = [("Cheap", [("Bus stop", "08:10"), ("Mid", "09:40")]),
                 ("Dear", [("Coach stop", "08:45"), ("Mid", "09:40")]), ("Last", [("Mid", "10:00"), ("Town", "10:50")])]

        def plans(fares, when):
            res = run(feed(stops, buses, fares), HOME, self.FAR, *when, "--max-hours", "6", "--traffic-factor", "1.0",
                      "--radius-km", "1")
            return [(o["legs"][0]["route"], th.fmt_t(o["board"]), o["transit_fare"]) for o in res["finish_with_ride"]
                    if o["final_ride"]["from"] == "Town"]
        dear, same = {"Cheap": 8.0, "Dear": 45.0, "Last": 8.0}, {"Cheap": 8.0, "Dear": 8.0, "Last": 8.0}
        self.assertEqual(plans(dear, depart("08:00")), [("Cheap", "08:10", 16.0)])
        self.assertEqual(plans(same, depart("08:00")), [("Dear", "08:45", 16.0)])       # no dearer: leave later
        # with a deadline leaving later is worth money: both are listed
        self.assertEqual(plans(dear, arrive_by("11:30")), [("Dear", "08:45", 53.0), ("Cheap", "08:10", 16.0)])
        self.assertEqual(plans(same, arrive_by("11:30")), [("Dear", "08:45", 16.0)])

    def test_nobody_gets_off_a_vehicle_that_goes_on_to_the_door(self):
        # the slow train passes Edge and is at the door before a ride from Edge would be; the fast one costs more
        stops = {"Far": 43.4000, "Mid": 43.7000, "Edge": 43.9650, "Door St": 43.9995, "Mid fast": 43.7005,
                 "Door fast": 43.9996}
        coach, fast = ("C", [("Far", "09:00"), ("Mid", "09:30")]), ("F", [("Mid fast", "09:45"), ("Door fast", "10:10")])
        fares = {"C": 8.0, "S": 8.0, "F": 30.0}
        for last, listed in ((("Door St", "10:15"), []), (("Door St", "10:40"), ["Edge"])):
            slow = ("S", [("Mid", "09:40"), ("Edge", "10:06"), last])
            res = run(feed(stops, [coach, slow, fast], fares), HOME, self.FAR, *depart("08:00"), "--max-hours", "6")
            self.assertEqual(from_stops(res), listed, last)
            self.assertEqual(res["finish_info"]["hidden"]["beaten"] > 0, True)
            # staying on is a plan of its own, next to the faster and dearer change
            self.assertEqual([[lg["route"] for lg in o["legs"] if lg["type"] == "ride"] for o in res["pareto"]],
                             [["C", "F"]] + ([] if listed else [["C", "S"]]), last)

    def test_no_plan_that_costs_more_than_riding_all_the_way(self):
        # the first ride is 11 km here, so rides + fare come to more than the saving asked for
        full = self.plan([self.A], {"A": 29.99})["ride_all"]["cost"]
        for fare, listed in ((29.99, True), (0.75 * full, False), (1.2 * full, False)):
            res = self.plan([self.A], {"A": fare})
            self.assertEqual(from_stops(res), ["Stop A"] if listed else [], fare)
            for o in res["finish_with_ride"]:
                self.assertLessEqual(o["total_ride_cost"] + o["transit_fare"], 0.8 * full + 0.01)

    def test_what_is_left_out_is_counted_with_the_reason(self):
        dear = ("D", [("Start", "09:50"), ("Stop B", "10:40")])
        res = self.plan([self.A, dear], {"A": 9.99, "D": 130.0})
        self.assertEqual(from_stops(res), ["Stop A"])
        self.assertEqual(res["finish_info"]["hidden"]["dear"], 1)
        text = self.plan([self.A, dear], {"A": 9.99, "D": 130.0}, text=True)
        line = next(ln for ln in text.splitlines() if ln.startswith("NOT SHOWN"))
        self.assertIn("1 more plan that finishes with a ride: ", line)
        self.assertIn("1 saving less than", line)
        self.assertIn("--min-saving", line)

    def test_a_plan_left_out_for_an_unknown_fare_is_named(self):
        # B's fare is not in the data: it counts as the dearest known one (A, 29.99) and then loses to A
        res = self.plan([self.A, self.B], {"A": 29.99})
        self.assertEqual(from_stops(res), ["Stop A"])
        hidden = res["finish_info"]["hidden"]
        self.assertEqual((hidden["unknown_fare"], hidden["beaten"]), (1, 0))
        self.assertEqual((hidden["unknown"][0]["from"], hidden["unknown"][0]["fare_unknown"]),
                         ("Stop B", ["Test Transit"]))
        text = self.plan([self.A, self.B], {"A": 29.99}, text=True)
        line = next(ln for ln in text.splitlines() if ln.startswith("NOT SHOWN"))
        self.assertIn("rides ~20 CAD + the Test Transit fare, the last ride from Stop B, arrive 11:32", line)

    def test_nothing_listed_for_an_unknown_fare_is_said(self):
        # A saves too little; B would save a lot unless its unknown fare is as dear as A's
        slow = ("A", [("Start", "10:10"), ("Stop A", "11:30")])
        res = self.plan([slow, self.B], {"A": 95.0})
        self.assertEqual(from_stops(res), [])
        hidden = res["finish_info"]["hidden"]
        self.assertEqual((hidden["unknown_fare"], hidden["dear"]), (1, 1))
        w = warned(res, "none is listed")
        self.assertIn("the last ride from Stop B", w)
        self.assertNotIn("The cheapest", w)                                    # one plan to look up is enough
        self.assertIn("look it up", w)

    def test_an_unknown_fare_that_would_not_help_is_not_named(self):
        res = self.plan([self.A, self.B], {"A": 2.00})                         # A is cheaper even if B is free
        hidden = res["finish_info"]["hidden"]
        self.assertEqual((from_stops(res), hidden["unknown_fare"], hidden["beaten"]), (["Stop A"], 0, 1))

    def test_an_unknown_fare_does_not_push_out_a_known_one(self):
        # two buses to the same stop at the same time; the one that leaves later has no fare data. It counts as the
        # dearest known fare, also when every plan costs more than riding all the way, which --min-saving -40 allows
        stops = {"Start": 43.3010, "Other": 43.2990, "Edge": 43.4990}
        buses = [("K", [("Start", "22:10"), ("Edge", "22:50")]), ("U", [("Other", "22:12"), ("Edge", "22:50")])]
        for fare, more in ((12.0, []), (40.0, ["--min-saving", "-40"])):
            res = run(feed(stops, buses, {"K": fare}), HOME, DOOR, *depart("22:00"), "--final-ride", "on", *more)
            self.assertEqual([(o["legs"][0]["route"], o["transit_fare"]) for o in res["finish_with_ride"]],
                             [("K", fare)], more)

    def test_the_ones_past_top_are_counted(self):
        # four stops, each a cheaper last ride and a later arrival than the one before; --top 4 lists two of them
        stops = {"Start": 43.3010, "P": 43.7200, "Q": 43.8000, "R": 43.8800, "S": 43.9500}
        buses = [(x, [("Start", "10:10"), (x, t)]) for x, t in zip("PQRS", ("10:40", "11:05", "11:30", "11:50"))]
        for fares in ({x: 5.0 for x in "PQRS"}, None):
            p = feed(stops, buses, fares)
            args = [p, HOME, self.FAR, *depart("10:00"), "--traffic-factor", "1.0"]
            self.assertEqual(from_stops(run(*args)), ["P", "Q", "R", "S"])
            res = run(*args, "--top", "4")
            self.assertEqual(from_stops(res), ["P", "S"])
            hidden = res["finish_info"]["hidden"]
            self.assertEqual((hidden["past_top"], hidden["unknown_fare"], hidden["beaten"]), (2, 0, 0))
            self.assertIn("NOT SHOWN  2 more plans that finish with a ride: 2 past --top 4.",
                          run(*args, "--top", "4", text=True))

    def test_guard_an_unknown_fare_alone_is_still_listed(self):
        res = self.plan([self.B], None)
        self.assertEqual(from_stops(res), ["Stop B"])
        self.assertIsNone(res["finish_with_ride"][0]["transit_fare"])

    def test_a_hub_plan_is_compared_with_its_fare(self):
        # a bus to the door from 7 km up the road costs 60 and is a little faster; the coach costs 5
        stops = dict(self.STOPS, **{"Hub": 43.3600, "Door St": 43.9990})
        p = feed(stops, [("H", [("Hub", "10:20"), ("Door St", "11:20")]), self.B], {"H": 60.0, "B": 5.0})
        res = run(p, HOME, self.FAR, *depart("09:30"), "--traffic-factor", "1.0", "--final-ride", "on")
        hub = next(o for o in res["pareto"] if o["hub"] == "Hub")
        o = next(o for o in res["finish_with_ride"] if o["final_ride"]["from"] == "Stop B")
        self.assertLess(hub["arrive"], o["arrive"])
        self.assertLess(hub["ride_cost"], o["total_ride_cost"])               # the hub wins on the rides alone
        self.assertLess(o["total_ride_cost"] + 5.0, hub["ride_cost"] + 60.0)


class StayingOnTheVehicle(unittest.TestCase):
    """A hub is listed with its fastest connection. When that one is too dear, a cheaper vehicle from the same hub that
    goes all the way was not listed; only getting off it early, for a ride, was."""
    STOPS = {"Walk stop": 43.3010, "Hub": 43.3530, "Middle": 43.4200, "Edge": 43.4990, "Door St": 43.5290,
             "Door side": (43.5285, LON + 0.0020)}
    SLOW = ("W", [("Walk stop", "22:28"), ("Door St", "23:40")])                     # on foot, an hour later
    FAST = [("A", [("Hub", "22:39"), ("Middle", "22:48")]), ("B", [("Middle", "22:52"), ("Door side", "23:02")])]
    FARES = {"W": 4.0, "A": 30.0, "B": 30.0, "T": 6.0}

    def plan(self, through, *when):
        return run(feed(self.STOPS, [self.SLOW, through] + self.FAST, self.FARES), HOME, DOOR, *when,
                   "--final-ride", "on")

    def test_the_vehicle_that_goes_to_the_door_is_listed(self):
        through = ("T", [("Hub", "22:38"), ("Edge", "23:04"), ("Door St", "23:09")])
        for when in (depart("22:05"), arrive_by("23:30")):
            res = self.plan(through, *when)
            self.assertEqual(from_stops(res), [])                            # nobody gets off at Edge for a ride
            self.assertEqual([o["hub"] for o in res["pareto"]], ["Hub"])
            o = res["pareto"][0]
            self.assertEqual([(lg["type"], lg.get("route"), lg["to"]) for lg in o["legs"]],
                             [("ride", "T", "Door St"), ("walk", None, "destination")])
            self.assertEqual((th.fmt_t(o["board"]), th.fmt_t(o["legs"][0]["arrive"]), o["legs"][0]["stops"]),
                             ("22:38", "23:09", 2))
            self.assertEqual((o["transit_fare"], o["fare_complete"]), (6.0, True))
            self.assertEqual(o["arrive"], o["legs"][0]["arrive"] + o["legs"][1]["seconds"])
            # the hub is on the list, so the lines about hidden hubs leave it out: only Middle costs too much
            self.assertEqual((res["others"], res["hidden_hubs"]["same_vehicle"]), ([], 0))
            self.assertTrue(warned(res, "saves less than").startswith("1 hubs hidden"), warned(res, "saves less than"))

    def test_its_backup_is_another_vehicle(self):
        through = ("T", [("Hub", "22:38"), ("Edge", "23:04"), ("Door St", "23:09")])
        later = ("T", [("Hub", "23:08"), ("Edge", "23:34"), ("Door St", "23:39")])
        stops = [self.SLOW, through, later] + self.FAST
        o = run(feed(self.STOPS, stops, self.FARES), HOME, DOOR, *depart("22:05"), "--final-ride", "on")["pareto"][0]
        self.assertEqual(th.fmt_t(o["backup"]["board"]), "22:39")
        o = run(feed(self.STOPS, stops, self.FARES), HOME, DOOR, *arrive_by("23:50"), "--final-ride", "on")["pareto"][0]
        self.assertEqual(th.fmt_t(o["board"]), "23:08")
        self.assertIn(th.fmt_t(o["backup"]["board"]), ("22:38", "22:39"))

    def test_a_ride_that_is_there_first_counts_only_without_a_deadline(self):
        through = ("T", [("Hub", "22:38"), ("Edge", "23:04"), ("Door St", "23:25")])
        res = self.plan(through, *depart("22:05"))
        self.assertEqual(from_stops(res)[:1], ["Edge"])
        res = self.plan(through, *arrive_by("23:30"))                # as late to leave, in time, and 12 cheaper
        self.assertEqual((from_stops(res), [o["legs"][0]["to"] for o in res["pareto"]]), ([], ["Door St"]))
        res = self.plan(through, *arrive_by("23:25"))                                      # too late for this one
        self.assertEqual((from_stops(res), res["pareto"]), (["Edge"], []))

    def by_zone(self, edge, door):
        """The plan when the through vehicle costs `edge` as far as Edge and `door` all the way."""
        real = th.journey_fare

        def fare(net, legs, *a, **k):
            total, cur, parts, complete = real(net, legs, *a, **k)
            last = [lg for lg in legs if lg["type"] == "ride"][-1]
            return ((edge if last["to"] == "Edge" else door) if last["route"] == "T" else total), cur, parts, complete
        with mock.patch.object(th, "journey_fare", fare):
            return self.plan(("T", [("Hub", "22:38"), ("Edge", "23:04"), ("Door St", "23:09")]), *depart("22:05"))

    def test_guard_getting_off_for_much_less_stays(self):
        # the last stretch of a coach can cost more than a ride: then getting off is the cheaper plan
        res = self.by_zone(2.0, 26.0)
        self.assertEqual((from_stops(res), res["pareto"]), (["Edge"], []))

    def test_guard_getting_off_stays_when_staying_on_saves_too_little_to_be_listed(self):
        # about as dear, but just past what --min-saving allows: then it is no plan to replace the other one with
        res = self.by_zone(9.0, 23.0)
        o, top = res["finish_with_ride"][0], res["ride_all"]["cost"] - res["finish_info"]["hidden"]["min_saving"]
        self.assertEqual((from_stops(res), res["pareto"]), (["Edge"], []))
        self.assertLess(o["total_ride_cost"] + o["transit_fare"], top)
        self.assertEqual([x["hub"] for x in self.by_zone(9.0, 22.0)["pareto"]], ["Hub"])

    def test_the_faster_vehicle_from_the_same_hub_stays_listed(self):
        # of the two plans that are there first one has an unknown fare; the other one starts where the cheap bus does
        stops = dict(self.STOPS, Other=43.3380)
        buses = [self.SLOW, ("N", [("Other", "22:36"), ("Door St", "23:00")]),
                 ("F", [("Hub", "22:40"), ("Door St", "23:00")]),
                 ("T", [("Hub", "22:45"), ("Edge", "23:10"), ("Door St", "23:20")])]
        res = run(feed(stops, buses, {"W": 4.0, "F": 16.0, "T": 6.0}), HOME, DOOR, *depart("22:05"),
                  "--final-ride", "on")
        self.assertEqual([(o["hub"], o["legs"][0]["route"]) for o in res["pareto"]], [("Other", "N"), ("Hub", "T")])
        self.assertEqual([(o["hub"], o["legs"][0]["route"]) for o in res["others"]], [("Hub", "F")])

    def test_the_second_opinion_is_about_the_fastest_connection(self):
        # Transitous knows no fares and answers with the dear change, one minute after the bus that is listed
        trip = {"startTime": "2026-10-16T02:39:00Z", "endTime": "2026-10-16T03:05:00Z", "legs": [
            {"mode": m, "agencyName": "Test Transit", "routeShortName": r, "startTime": "2026-10-16T%sZ" % a,
             "endTime": "2026-10-16T%sZ" % b, "from": {"name": x}, "to": {"name": y}} for m, r, a, b, x, y in (
                ("BUS", "A", "02:39:00", "02:48:00", "Hub", "Middle"),
                ("BUS", "B", "02:52:00", "03:02:00", "Middle", "Door side"),
                ("WALK", "", "03:02:00", "03:05:00", "Door side", "END"))]}
        asked = []

        def http_get(url, *a, **k):
            asked.append(url)
            return json.dumps({"itineraries": [trip]}).encode()
        through = ("T", [("Hub", "22:38"), ("Edge", "23:04"), ("Door St", "23:09")])
        with mock.patch.object(th, "http_get", side_effect=http_get):
            res = self.plan(through, *depart("22:05"), "--crosscheck")
        self.assertEqual([o["legs"][0]["route"] for o in res["pareto"]], ["T"])
        self.assertEqual(len(asked), 2)                                        # the whole trip, and this hub once
        self.assertEqual([(h["hub"], h["ours"]["board"], h["verdict"]) for h in res["crosscheck"]["hubs"]],
                         [("Hub", "22:39", "agrees")])
        self.assertNotIn("Hub", warned(res, "Transitous finds a better connection") or "")


# --------------------------------------------------------- with a deadline: the traffic when the last ride starts
class LastRideBeforeADeadline(unittest.TestCase):
    """A 50 km last ride after the 09:22 arrival of a bus: about 60 min in the weekday peak, which ends at 09:30, and
    54 min after it. The ride starts at 09:29."""
    STOP, FAR = 43.8000, 44.1300
    EARLY = ("K", [("Start", "08:00"), ("Stop", "09:00")])
    BUS = ("K", [("Start", "08:20"), ("Stop", "09:22")])

    def plan(self, buses, when, *more):
        return run(feed({"Start": 43.3010, "Stop": self.STOP}, buses), HOME, self.FAR, *when, *more)

    def test_the_ride_is_timed_and_priced_in_the_traffic_of_its_own_start(self):
        by = self.plan([self.EARLY, self.BUS], arrive_by("10:40"))["finish_with_ride"][0]
        leaving = self.plan([self.EARLY, self.BUS], depart("08:10"))["finish_with_ride"][0]
        self.assertEqual(by["board"], leaving["board"])
        self.assertEqual(by["final_ride"]["min"], leaving["final_ride"]["min"])
        self.assertEqual(by["final_ride"]["cost"], leaving["final_ride"]["cost"])
        self.assertAlmostEqual(by["arrive"], leaving["arrive"], delta=1)
        self.assertEqual(th.fmt_t(by["backup"]["arrive"]), "10:07")

    def test_a_ride_that_gets_too_late_moves_to_the_bus_before(self):
        res = self.plan([self.EARLY, self.BUS], arrive_by("10:30"))            # 3 min spare: there by 10:27
        o = res["finish_with_ride"][0]
        self.assertEqual((th.fmt_t(o["board"]), th.fmt_t(o["arrive"])), ("08:00", "10:07"))
        self.assertEqual(len(res["finish_with_ride"]), 1)

    def test_without_a_bus_before_it_the_reason_is_given(self):
        res = self.plan([self.BUS], arrive_by("10:30"))
        self.assertEqual(res["finish_with_ride"], [])
        w = warned(res, "misses the deadline")
        self.assertIn("Stop", w)
        self.assertIn("later one", w)
        self.assertIsNone(warned(res, "no plan reaches them"))

    def test_no_listed_plan_or_earlier_option_is_late(self):
        for m in range(12, 42):
            res = self.plan([self.EARLY, self.BUS], arrive_by("10:%02d" % m))
            limit = hms(10, m) - 180
            for o in res["finish_with_ride"]:
                self.assertLessEqual(o["arrive"], limit)
                self.assertLessEqual((o["backup"] or o)["arrive"], limit)
            self.assertTrue(res["finish_with_ride"] or warned(res, "misses the deadline"))


# ----------------------------------------------------------------- as good and with fewer changes: that one
class FewerVehicles(unittest.TestCase):
    """Two plans within three minutes and about the same cost: the one with fewer changes is listed first."""
    DEST = 43.6000
    WEST, EAST = (43.4000, LON - 0.0300), (43.4000, LON + 0.0300)              # two hubs, the same ride from home

    @staticmethod
    def names(hubs):
        return [h for h in hubs if h != "Mid"]                                 # the stop to change at: sooner, dearer

    def hubs(self, direct_arrives, when=depart("09:40"), west=WEST):
        p = feed({"West": west, "East": self.EAST, "Mid": 43.5000, "Door St": 43.5990},
                 [("W", [("West", "10:20"), ("Door St", direct_arrives)]),
                  ("E1", [("East", "10:20"), ("Mid", "10:40")]), ("E2", [("Mid", "10:50"), ("Door St", "11:10")])])
        res = run(p, HOME, self.DEST, *when, "--traffic-factor", "1.0")
        return self.names(o["hub"] for o in res["pareto"]), self.names(o["hub"] for o in res["others"])

    def test_best_trade_offs(self):
        self.assertEqual(self.hubs("11:12"), (["West"], ["East"]))

    def test_with_a_deadline(self):
        # West leaves two minutes before East: as good, and no change on the way
        p = feed({"West": self.WEST, "East": self.EAST, "Mid": 43.5000, "Door St": 43.5990},
                 [("W", [("West", "10:18"), ("Door St", "11:08")]),
                  ("E1", [("East", "10:20"), ("Mid", "10:40")]), ("E2", [("Mid", "10:50"), ("Door St", "11:08")])])
        res = run(p, HOME, self.DEST, *arrive_by("11:30"), "--traffic-factor", "1.0")
        self.assertEqual(self.names(o["hub"] for o in res["pareto"]), ["West"])

    def test_guard_more_than_three_minutes_is_worth_a_change(self):
        self.assertEqual(self.hubs("11:14")[0], ["East"])

    def test_guard_a_clearly_dearer_ride_is_not_as_good(self):
        self.assertEqual(self.hubs("11:12", west=(43.4300, LON - 0.0300))[0], ["East"])

    def test_the_hubs_after_the_best_ones(self):
        # one coach calls at First St, Cross St and Last St. From First St, changing at Cross St gains two minutes;
        # from Last St the same coach goes to the door, for about the same ride
        p = feed({"Best": (43.3900, LON - 0.0400), "First St": 43.4000, "Cross St": (43.4060, LON + 0.1000),
                  "Last St": 43.4120, "Door St": 43.5990},
                 [("B", [("Best", "10:10"), ("Door St", "11:00")]),
                  ("Q", [("Cross St", "10:35"), ("Door St", "11:18")]),
                  ("V", [("First St", "10:20"), ("Cross St", "10:30"), ("Last St", "10:42"), ("Door St", "11:20")])])
        res = run(p, HOME, self.DEST, *depart("09:30"), "--traffic-factor", "1.0")
        self.assertEqual([o["hub"] for o in res["pareto"]], ["Best"])
        others = [o["hub"] for o in res["others"]]
        self.assertIn("Last St", others)
        self.assertNotIn("First St", others)

    def test_not_for_one_that_a_cheaper_hub_beats(self):
        # the direct bus calls at Near St first: the same arrival for a much shorter ride, so West is no swap for East
        p = feed({"Near St": (43.3300, LON - 0.0300), "West": self.WEST, "East": self.EAST, "Mid": 43.5000,
                  "Door St": 43.5990},
                 [("W", [("Near St", "10:10"), ("West", "10:20"), ("Door St", "11:12")]),
                  ("E1", [("East", "10:20"), ("Mid", "10:40")]), ("E2", [("Mid", "10:50"), ("Door St", "11:10")])])
        res = run(p, HOME, self.DEST, *depart("09:40"), "--traffic-factor", "1.0")
        self.assertEqual(self.names(o["hub"] for o in res["pareto"]), ["East", "Near St"])

    def finish(self, direct_arrives):
        p = feed({"Start": 43.3010, "Mid": 43.8000, "Left": (43.9500, LON - 0.0300), "Right": (43.9500, LON + 0.0300)},
                 [("D", [("Start", "10:10"), ("Left", direct_arrives)]),
                  ("R1", [("Start", "10:10"), ("Mid", "10:50")]), ("R2", [("Mid", "11:00"), ("Right", "11:20")])])
        return self.names(from_stops(run(p, HOME, 44.0000, *depart("10:00"), "--traffic-factor", "1.0")))

    def test_plans_that_end_with_a_ride(self):
        self.assertEqual(self.finish("11:22"), ["Left"])

    def test_guard_plans_that_end_with_a_ride(self):
        self.assertEqual(self.finish("11:24"), ["Right"])


# ------------------------------------------------------------------------------------ the lines around the plans
class TheNoteAboutTransit(unittest.TestCase):
    """The NOTE for a trip where no first ride gains time may not talk anybody out of a plan listed below it."""
    NEAR = {"Start": 43.3010, "Junction": 43.5000, "Door St": 43.5290}
    COACH = ("C", [("Start", "10:10"), ("Junction", "10:40")])
    LOCAL = ("L", [("Junction", "11:00"), ("Door St", "11:30")])
    FAR = {"Start": 43.3010, "Junction": 43.9500, "Door St": 43.9990}
    FAST = ("C", [("Start", "10:10"), ("Junction", "10:50")])
    SLOW = ("L", [("Junction", "11:05"), ("Door St", "11:35")])

    def text(self, stops, buses, dest, *more, when=depart("10:00")):
        return run(feed(stops, buses), HOME, dest, *when, "--traffic-factor", "1.0", *more, text=True)

    def check(self, text):
        n = note(text)
        self.assertIn("FINISH WITH A RIDE (transit", text)
        self.assertIn("see FINISH WITH A RIDE", n)
        self.assertNotIn("otherwise transit only", n)
        self.assertNotIn("Recommend transit only", n)
        return n

    def test_when_riding_all_the_way_is_faster_too(self):
        n = self.check(self.text(self.NEAR, [self.COACH, self.LOCAL], DOOR, "--final-ride", "on"))
        self.assertIn("a ride at the end gains 36 min", n)
        self.assertIn("(arrive 10:56, ", n)
        self.assertIn("Riding all the way gains", n)

    def test_when_riding_all_the_way_gains_nothing(self):
        n = self.check(self.text(self.FAR, [self.FAST, self.SLOW], 44.0000))
        self.assertNotIn("Riding all the way", n)
        self.assertNotIn("no ride option gains", n)

    def test_with_a_deadline_it_says_when_to_leave(self):
        early = [("C", [("Start", "09:10"), ("Junction", "09:40")]), self.COACH, self.LOCAL,
                 ("C", [("Start", "10:40"), ("Junction", "11:10")])]
        n = self.check(self.text(self.NEAR, early, DOOR, "--final-ride", "on", when=arrive_by("11:35")))
        self.assertIn("gains 30 min", n)
        self.assertIn("(leave by 10:35, ", n)

    def test_own_car(self):
        for stops, buses, dest in ((self.NEAR, [self.COACH, self.LOCAL], DOOR),
                                   (self.FAR, [self.FAST, self.SLOW], 44.0000)):
            with mock.patch.object(th, "http_get", return_value=b'{"elements": []}'):
                n = self.check(self.text(stops, buses, dest, "--final-ride", "on", "--access", "car",
                                         "--min-saving", "-200"))
            self.assertIn("no drive-to-transit hub beats transit only", n)

    def test_guard_without_such_a_plan_the_note_is_as_before(self):
        n = note(self.text(self.NEAR, [self.COACH, self.LOCAL], DOOR, "--final-ride", "off"))
        self.assertIn("Riding all the way gains 56 min for ~", n)
        self.assertTrue(n.endswith("; otherwise transit only."), n)
        n = note(self.text(self.FAR, [self.FAST, self.SLOW], 44.0000, "--final-ride", "off"))
        self.assertTrue(n.startswith("NOTE  no ride option gains 10+ min over transit only. Recommend transit only"), n)

    def test_guard_the_short_ride_is_offered_only_when_it_is_printed(self):
        stops = dict(self.NEAR, Start=43.3090)                                 # a 1 km walk, so the short ride shows
        for s, shown in ((stops, True), (self.NEAR, False)):
            for final in ("on", "off"):
                text = self.text(s, [self.COACH, self.LOCAL], DOOR, "--final-ride", final, when=depart("09:40"))
                self.assertEqual("or ride to that stop instead of walking" in text, shown)
                self.assertEqual("(or the short ride to its first stop)" in note(text), shown)


class WhyNoPlanEndsWithARide(unittest.TestCase):
    """Nothing listed: the warning says whether the price, the time gained or the timetable is the reason."""
    STOPS = {"Start": 43.3010, "Stop": 43.9200}
    BUS = ("K", [("Start", "10:10"), ("Stop", "11:10")])

    def plan(self, buses, *more, stops=None, dest=44.0000, when=depart("10:00"), fares=None):
        with mock.patch.object(th, "http_get", return_value=b'{"elements": []}'):
            return run(feed(stops or self.STOPS, buses, fares), HOME, dest, *when, "--traffic-factor", "1.0", *more)

    def test_own_car_names_the_price(self):
        for when, clock in ((depart("10:00"), "arrives 11:"), (arrive_by("12:30"), "leaves by 10:0")):
            res = self.plan([self.BUS], "--access", "car", when=when)
            self.assertEqual(res["finish_with_ride"], [])
            w = warned(res, "none is listed")
            self.assertIn("1 costing more than driving all the way (--min-saving)", w)
            self.assertIn("the last ride from Stop, costs ~21 CAD plus the Test Transit fare and %s" % clock, w)
            self.assertIn("against ~%.0f for driving all the way" % res["ride_all"]["cost"], w)
            self.assertIsNone(warned(res, "no plan reaches them"))
            self.assertIsNone(warned(res, "--max-hours"))
            self.assertIsNotNone(warned(res, "no transit stop within 3000 m of the destination", "ends with a ride"))
            self.assertIsNone(warned(res, "FINISH WITH A RIDE"))               # there is no such section to see

    def test_a_ride_names_the_price(self):
        res = self.plan([self.BUS], fares={"K": 300.0})
        w = warned(res, "none is listed")
        self.assertIn("1 saving less than", w)
        self.assertIn("costs ~321 CAD and arrives", w)
        self.assertIsNone(warned(res, "--max-hours"))

    def test_too_little_gained(self):
        through = ("K", [("Start", "10:10"), ("Stop", "11:10"), ("Door St", "11:22")])
        res = self.plan([through], "--final-ride", "on", stops=dict(self.STOPS, **{"Door St": 43.9990}))
        self.assertIsNotNone(res["transit_only"])
        w = warned(res, "none is listed")
        self.assertIn("1 gaining less than 10 min over transit only (--min-gain-min)", w)
        self.assertNotIn("The cheapest", w)
        self.assertIsNone(warned(res, "no plan reaches them"))

    def test_guard_no_connection_still_blames_the_timetable(self):
        # the only bus into Stop leaves from Away at 10:02, when nobody can be there: Stop has arrivals all the same
        res = self.plan([("K", [("Away", "10:02"), ("Stop", "11:10")])], stops=dict(self.STOPS, Away=43.4300))
        self.assertIsNone(warned(res, "none is listed"))
        self.assertTrue(warned(res, "Stop", "have arrivals") or warned(res, "no stop within", "can be reached"))
        self.assertIsNone(warned(res, "no stop within", "has arrivals"))
        self.assertIsNotNone(warned(res, "Try a longer --max-hours"))

    def test_guard_no_arrivals_at_all(self):
        res = self.plan([("K", [("Away", "10:20"), ("Mid", "11:10")]), ("K", [("Away", "05:20"), ("Stop", "06:10")])],
                        stops=dict(self.STOPS, Away=43.4300, Mid=43.5000))
        self.assertIsNotNone(warned(res, "no stop within", "has arrivals in the window"))


class ClockTimesAndTheirDay(unittest.TestCase):
    """A plan for a deadline after midnight starts the day before: the output says which day its times count from."""
    BUSES = [("K", [("Start", "23:10"), ("Door St", "23:55")])]
    STOPS = {"Start": 43.3010, "Door St": 43.5290}

    def both(self, when):
        p = feed(self.STOPS, self.BUSES)
        return run(p, HOME, DOOR, *when), run(p, HOME, DOOR, *when, text=True)

    def test_a_deadline_after_midnight(self):
        res, text = self.both(arrive_by("00:30", "2026-10-16"))
        self.assertEqual(res["base_date"], "2026-10-15")
        self.assertEqual(th.fmt_t(res["transit_only"]["legs"][0]["depart"]), "23:10")
        lines = text.splitlines()
        self.assertTrue(lines[1].startswith("WHEN "), lines[1])
        self.assertIn("clock times are on Thu 2026-10-15", lines[2])

    def test_guard_the_same_day_needs_no_line(self):
        for when in (arrive_by("23:59"), depart("22:50"), depart("23:00")):
            res, text = self.both(when)
            self.assertEqual(res["base_date"], DAY)
            self.assertNotIn("clock times are on", text)

    def test_hand_entered_times_name_the_day_they_leave_on(self):
        def hand_entered(net, *a, **k):
            out = _LOAD_FEED(net, *a, **k)
            net.assumed_trips.update(range(len(net.trips)))
            return out
        late = ("K", [("Start", "24:10"), ("Door St", "24:55")])
        with mock.patch.object(th, "load_feed", side_effect=hand_entered):
            res = run(feed(self.STOPS, self.BUSES + [late]), HOME, DOOR, *arrive_by("01:30", "2026-10-16"))
        self.assertEqual(th.fmt_t(res["transit_only"]["legs"][0]["depart"]), "00:10 (+1d)")
        self.assertIn("the times used on 2026-10-16 are assumed", warned(res, "assumed"))


class LeaveByForAWalk(unittest.TestCase):
    """A plan that starts on foot is left for, not booked."""
    BUSES = [("K", [("Start", "%02d:10" % h), ("Stop", "%02d:10" % (h + 1))]) for h in (9, 10)]
    STOPS = {"Start": 43.3010, "Stop": 43.9200}

    def test_the_first_line_says_when_to_leave(self):
        text = run(feed(self.STOPS, self.BUSES), HOME, 44.0000, *depart("10:00"), text=True)
        self.assertIn(" 1. walk to the first stop, leave by 10:05, board 10:10, ARRIVE ", text)

    def test_the_earlier_option_says_leave_too(self):
        text = run(feed(self.STOPS, self.BUSES), HOME, 44.0000, *arrive_by("12:30"), text=True)
        self.assertIn(" 1. walk to the first stop, leave by 10:05, board 10:10, ARRIVE ", text)
        self.assertIn("    safer earlier option: leave by 09:05, ", text)
        self.assertNotIn("book by 09:05", text)

    def test_guard_a_ride_is_still_booked(self):
        text = run(feed(dict(self.STOPS, Start=43.3600), self.BUSES), HOME, 44.0000, *arrive_by("12:30"), text=True)
        self.assertRegex(text, r" 1\. ride .* to Start ~.*, book by \d\d:\d\d, board 10:10")
        self.assertIn("    safer earlier option: book by ", text)


if __name__ == "__main__":
    unittest.main()
