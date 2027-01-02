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


def feed(stops, buses, fares=None):
    """A GTFS file. stops: {name: latitude or (latitude, longitude)}; buses: (route, [(stop, "HH:MM"), ...]), one
    vehicle each (a third item, 1: nobody can board there); fares: {route: price} (a route left out: no fare data)."""
    p = os.path.join(tempfile.mkdtemp(dir=_TMP), "f.zip")
    trips, times = [], []
    for n, (route, calls) in enumerate(buses):
        trips.append((route, "WK", "%s-%d" % (route, n), calls[-1][0]))
        times += [("%s-%d" % (route, n), c[1] + ":00", c[1] + ":00", c[0], k, c[2] if len(c) > 2 else 0, 0)
                  for k, c in enumerate(calls, 1)]
    make_feed(p, [(s, s) + (at if isinstance(at, tuple) else (at, LON)) for s, at in stops.items()], trips, times)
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
        self.assertIsNone(warned(res, "is sparse"))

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


# ------------------------------------------------------------------------------------ the lines around the plans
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


if __name__ == "__main__":
    unittest.main()
