"""Places with a ride-hail fee (airports, Gatineau), pickup points just off airport land, the Wait & Save range and
the 407 ETR toll line (trip_hubs.py, drive_route.ride_toll_407).

Offline: synthetic feeds and places, every network call mocked, a fixed clock. The shipped region data is checked
at the end.
Run: python -m unittest tests.test_ride_fees -v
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
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_engine import make_feed, pin_clock, th  # noqa: E402
import drive_route as dr  # noqa: E402
import tolls  # noqa: E402

REGIONS = {r["id"]: r for r in th.load_regions()}
GTHA, ONTARIO = REGIONS["gtha"], REGIONS["ontario"]
_CLOCK = pin_clock()


def setUpModule():
    _CLOCK.start()


def tearDownModule():
    _CLOCK.stop()


def box(lat, lon, half=0.004):
    return [[lat - half, lon - half], [lat - half, lon + half], [lat + half, lon + half], [lat + half, lon - half]]


def airport(lat, lon, **kw):
    a = {"name": "Test Airport (TST)", "airport": True, "app": "Uber", "outline": box(lat, lon),
         "terminals": [{"name": "Terminal 1", "lat": lat, "lon": lon}],
         "ride_fees": {"pickup": 5.0, "drop_off": 3.0, "as_of": "2026-02-22", "source": "https://example.org/terms"}}
    a.update(kw)
    return a


def zone(lat, lon, **kw):
    return dict({"name": "Overriver", "app": "Uber", "outline": box(lat, lon), "instead_of_out_of_area": True,
                 "ride_fees": {"drop_off": 4.0, "as_of": "2026-02-22", "source": "https://example.org/terms"}}, **kw)


CARD = {"label": "card", "currency": "CAD", "base": 2.0, "per_km": 1.0, "per_min": 0.0, "min_fare": 5.0,
        "booking_fee": 1.0, "tax": 0.10}
IN, OUT, FAR = (43.5000, -79.8000), (43.5100, -79.8000), (43.6000, -79.8000)


class Outline(unittest.TestCase):
    def test_point_in_a_concave_outline(self):
        # an L: the notch at the top right is outside although it is inside the bounding box
        ell = [[0, 0], [0, 4], [2, 4], [2, 2], [4, 2], [4, 0]]
        for pt, want in (((1, 1), True), ((1, 3), True), ((3, 1), True), ((3, 3), False), ((5, 1), False),
                         ((-1, 1), False), ((1, -1), False)):   # the last one is level with the closing edge
            self.assertEqual(th.in_outline(pt[0], pt[1], ell), want, pt)

    def test_fee_place_at(self):
        a = airport(*IN)
        self.assertIs(th.fee_place_at([a], *IN), a)
        self.assertIsNone(th.fee_place_at([a], *OUT))
        self.assertIsNone(th.fee_place_at(None, *IN))


class RideCost(unittest.TestCase):
    """Base 2 + 10 km x 1 + booking 1 = 13, x 1.10 tax = 14.30; the airport adds 5 or 3, taxed too."""

    def cost(self, ends, **kw):
        return th.ride_cost(dict(CARD, fee_places=[airport(*IN)], **kw), 10.0, 0.0, ends)

    def test_pickup_and_drop_off_fees(self):
        self.assertAlmostEqual(self.cost((OUT, FAR)), 14.30)
        self.assertAlmostEqual(self.cost((IN, FAR)), 14.30 + 5.50)
        self.assertAlmostEqual(self.cost((FAR, IN)), 14.30 + 3.30)
        self.assertAlmostEqual(self.cost((IN, IN)), 14.30 + 5.50 + 3.30)   # terminal to terminal pays both
        self.assertAlmostEqual(self.cost(None), 14.30)                     # no ends given: no fee

    def test_the_fee_is_fixed(self):
        # not scaled by the upfront-price calibration, and on top of the minimum fare
        self.assertAlmostEqual(self.cost((IN, FAR), uplift=1.2), 14.30 * 1.2 + 5.50)
        p = dict(CARD, fee_places=[airport(*IN)], min_fare=20.0)
        self.assertAlmostEqual(th.ride_cost(p, 1.0, 0.0, (IN, FAR)), 20.0 * 1.10 + 5.50)

    def test_city_fee_is_fixed_too(self):
        # Uber's terms: the minimum charge includes the booking fee; the per-trip city fee is a separate charge
        self.assertAlmostEqual(th.ride_cost(dict(CARD, min_fare=20.0, trip_fee=0.5), 1.0, 0.0), 20.5 * 1.10)
        self.assertAlmostEqual(th.ride_cost(dict(CARD, trip_fee=0.5, uplift=1.2), 10.0, 0.0), (13 * 1.2 + 0.5) * 1.10)

    def test_a_zone_surcharge_replaces_the_out_of_area_rate(self):
        area = {"min_lat": 43.4, "max_lat": 43.55, "min_lon": -79.9, "max_lon": -79.7}
        cost = lambda ends, zones: th.ride_cost(dict(CARD, service_area=area, out_of_area_per_km=0.35,   # noqa: E731
                                                     fee_places=zones), 10.0, 0.0, ends)
        self.assertAlmostEqual(cost((IN, FAR), []), (13 + 3.5) * 1.10)               # plain out of area: 0.35 x 10 km
        self.assertAlmostEqual(cost((IN, FAR), [zone(*FAR)]), (13 + 4.0) * 1.10)     # the flat surcharge instead
        self.assertAlmostEqual(cost((FAR, IN), [zone(*FAR)]), 13 * 1.10)             # nothing on the way back
        self.assertAlmostEqual(cost((FAR, FAR), [zone(*FAR)]), 13 * 1.10)            # nor for a ride inside the zone

    def test_an_airport_without_a_known_fee_adds_nothing(self):
        p = dict(CARD, fee_places=[airport(*IN, ride_fees=None)])
        self.assertAlmostEqual(th.ride_cost(p, 10.0, 0.0, (IN, FAR)), 14.30)

    def test_taxis_do_not_pay_the_ride_hail_fee(self):
        region = {"ride_fee_places": [airport(*IN)], "taxi_pricing_default": {"base": 4.0, "per_km": 2.0}}
        self.assertAlmostEqual(th.ride_cost(th.taxi_pricing(region, None), 10.0, 0.0, (IN, FAR)), 24.0)


    def test_a_place_can_have_its_own_minimum_for_pickups(self):
        card = dict(CARD, fee_places=[airport(*IN, ride_fees=None, pickup_min_fare=9.0)])
        cost = lambda km, *ends: th.ride_cost(card, km, 60.0, ends) / 1.1   # noqa: E731
        self.assertAlmostEqual(cost(1.0, IN, OUT), 9.0)     # 2 + 1 + 1 is below both minimums
        self.assertAlmostEqual(cost(1.0, OUT, IN), 5.0)     # only for a ride that starts there
        self.assertAlmostEqual(cost(20.0, IN, FAR), 23.0)   # a long ride is above it anyway


class Cards(unittest.TestCase):
    def test_an_area_card_does_not_inherit_the_home_citys_amounts(self):
        home = dict(CARD, trip_fee=0.5, wait_save={"range": [0.7, 0.9]}, fee_places=[zone(*FAR)])
        region = {"ride_pricing_areas": [{"name": "north", "boxes": [{"min_lat": 44, "max_lat": 45, "min_lon": -80,
                                                                      "max_lon": -79}], "pricing": {"per_km": 2.0}}],
                  "ride_pricing_outside": {"per_km": 3.0}}
        for pt, per_km in (((44.5, -79.5), 2.0), ((46.0, -79.5), 3.0)):
            p = th.pricing_at(region, pt[0], pt[1], home)
            self.assertEqual((p["per_km"], p["tax"], p["currency"]), (per_km, 0.10, "CAD"))
            for key in ("trip_fee", "wait_save", "fee_places"):
                self.assertNotIn(key, p)

    def test_a_cards_own_zone_comes_with_the_regions_airports(self):
        p = th.with_fee_places(dict(CARD, fee_places=[zone(*FAR)]), {"ride_fee_places": [airport(*IN)]})
        self.assertEqual([x["name"] for x in p["fee_places"]], ["Overriver", "Test Airport (TST)"])
        self.assertEqual(th.with_fee_places(CARD, None)["fee_places"], [])


class MergedRegions(unittest.TestCase):
    def test_places_come_from_every_region_of_the_trip(self):
        home = {"id": "h", "bbox": {"min_lat": 43, "max_lat": 44, "min_lon": -80, "max_lon": -79},
                "ride_fee_places": [airport(*IN, name="AAA")]}
        other = {"id": "o", "ride_fee_places": [airport(*FAR, name="BBB"), airport(*IN, name="AAA", app="copy")]}
        for extra, pricing_from in (([other], []), ([], [other])):
            view = th.merge_regions(home, extra, 43.5, -79.8, pricing_from)
            self.assertEqual([(p["name"], p["app"]) for p in view["ride_fee_places"]], [("AAA", "Uber"), ("BBB", "Uber")])
        self.assertEqual(th.merge_regions({"id": "h"}, [])["ride_fee_places"], [])


class Plans(unittest.TestCase):
    """O is the origin, H a stop 4 km north, A an airport stop further on, D the destination's stop."""
    O, H, A, D = (43.5000, -79.8000), (43.5360, -79.8000), (43.5800, -79.8000), (43.7000, -79.8000)
    WALK_OFF = [{"name": "Test Hotel, 1 Airport Rd", "lat": 43.5060, "lon": -79.8000, "verified": "2026-10-10",
                 "from": {"Terminal 1": {"min": 9, "how": "leave by door B and follow the sidewalk"}}}]
    RATE = {"label": "card", "currency": "CAD", "base": 2.0, "per_km": 1.0, "per_min": 0.0, "min_fare": 5.0,
            "tax": 0.0, "wait_save": {"range": [0.7, 0.9], "airport_range": [0.8, 0.95]}}

    def trip(self, places, *extra, when=("--depart", "2026-10-15 09:20"), more_stops=(), more_times=(), **kw):
        stops = [("H", "Hub stop", self.H[0], self.H[1]), ("A", "Airport stop", self.A[0], self.A[1]),
                 ("D", "Dest stop", self.D[0], self.D[1])] + list(more_stops)
        times = list(more_times)
        for n, h in enumerate((10, 11, 12)):
            t = "t%d" % n
            times += [(t, "%d:00:00" % h, "%d:00:00" % h, "H", 1, 0, 0), (t, "%d:10:00" % h, "%d:10:00" % h, "A", 2, 0, 0),
                      (t, "%d:30:00" % h, "%d:30:00" % h, "D", 3, 0, 0)]
        path = os.path.join(tempfile.mkdtemp(), "f.zip")
        make_feed(path, stops, [("1", "WK", t, "D") for t in sorted({x[0] for x in times})], times)
        region = {"id": "t", "name": "t", "timezone": "America/Toronto", "dst_rule": "na", "utc_std_offset_hours": -5,
                  "country": "CA", "pickup_wait_min": 5, "feeds": [], "ride_fee_places": places,
                  "ride_pricing": dict(self.RATE), "bbox": {"min_lat": 43.0, "max_lat": 44.0, "min_lon": -81.0,
                                                            "max_lon": -79.0}}
        region.update(kw)
        dest = kw.get("dest", (self.D[0] + 0.001, self.D[1]))
        args = ["--origin", "%.4f,%.4f" % self.O, "--dest", "%.4f,%.4f" % dest, when[0], when[1],
                "--region", "t", "--feed", "t=" + path, "--routing", "estimate", "--no-discover", "--min-saving", "0",
                "--all"] + list(extra)
        out = []
        for more in (["--json"], []):
            buf = io.StringIO()
            with mock.patch.object(th, "load_regions", return_value=[region]), \
                    mock.patch.object(th, "overpass_parking", return_value=[]), \
                    mock.patch.object(th, "check_network", side_effect=lambda h, timeout=6: {x: "ok" for x in h}), \
                    redirect_stdout(buf), redirect_stderr(io.StringIO()):
                th.main(args + more)
            out.append(buf.getvalue())
        return json.loads(out[0]), out[1]

    def hub(self, res, name):
        return next(o for o in res["all_options"] if o["hub"] == name)

    def test_a_trip_from_the_airport_pays_the_pickup_fee_on_every_first_ride(self):
        plain, _ = self.trip([])
        res, txt = self.trip([airport(*self.O, walk_off=self.WALK_OFF)])
        self.assertAlmostEqual(res["ride_all"]["cost"], plain["ride_all"]["cost"] + 5.0)
        for name in ("Hub stop", "Airport stop"):
            self.assertAlmostEqual(self.hub(res, name)["ride_cost"], self.hub(plain, name)["ride_cost"] + 5.0, places=2)
        p = res["pickup_place"]
        self.assertEqual((p["name"], p["fee"], p["as_of"]), ("Test Airport (TST)", 5.0, "2026-02-22"))
        off = p["walk_off"][0]
        self.assertEqual((off["name"], off["minutes"]), ("Test Hotel, 1 Airport Rd", 9))
        self.assertAlmostEqual(off["ride_all_cost"], plain["ride_all"]["cost"], places=2)
        line = next(x for x in txt.splitlines() if x.startswith("PICKUP"))
        for part in ("Test Airport (TST): Uber adds 5.00 CAD (no tax added) to a ride that starts there", "terms dated 2026-02-22"):
            self.assertIn(part, line)
        self.assertNotIn("may have gone up", line)
        for part in ("about 9 min from Terminal 1", "leave by door B", "only once you are there"):
            self.assertIn(part, txt)
        self.assertNotIn("outline", json.dumps(res["pricing"]))   # the map data stays out of the output
        self.assertNotIn("pickup or drop-off fee)", txt)          # said once, not on every option

    def test_the_line_shows_tax_the_note_and_where_to_meet(self):
        places = [airport(*self.O, note="A note from the file.", meet="level 1, door C")]
        res, txt = self.trip(places, ride_pricing=dict(self.RATE, tax=0.13))
        self.assertIn("Uber adds 5.65 CAD (5.00 + tax) to a ride that starts there", txt)
        self.assertIn("A note from the file.", txt)
        self.assertIn("where to meet the car: level 1, door C", txt)
        self.assertEqual(res["pickup_place"]["walk_off"], [])
        self.assertNotIn("a walk away:", txt)

    def test_the_walk_starts_at_the_nearest_terminal(self):
        # Terminal 1 is at O, Terminal 3 is 1.1 km north of it
        ways = {"Terminal 1": {"min": 25, "how": "take the train first"}, "Terminal 3": {"min": 8, "how": "door A"}}
        north = (self.O[0] + 0.010, self.O[1])
        land = airport(*self.O, outline=box(self.O[0], self.O[1], 0.02),
                       terminals=[{"name": "Terminal 1", "lat": self.O[0], "lon": self.O[1]},
                                  {"name": "Terminal 3", "lat": north[0], "lon": north[1]}],
                       walk_off=[dict(self.WALK_OFF[0], lat=43.5300, **{"from": ways})])
        for start, name, minutes in ((self.O, "Terminal 1", 25), (north, "Terminal 3", 8)):
            res, txt = self.trip([land], "--origin", "%.4f,%.4f" % start)
            off = res["pickup_place"]["walk_off"][0]
            self.assertEqual((off["from"], off["minutes"], off["how"]), (name, minutes, ways[name]["how"]))
            self.assertIn("about %d min from %s (%s)" % (minutes, name, ways[name]["how"]), txt)
            self.assertIn("43.53", off["uber"])                      # the link starts at the hotel
            self.assertNotIn("%.4f" % start[0], off["uber"])
            self.assertNotIn("nearest terminal", txt)

    def test_a_walk_between_terminals_names_the_train(self):
        # Terminal 1 is at O with a bus stop, Terminal 3 is 1.1 km north of it
        north = (self.O[0] + 0.010, self.O[1])
        terminals = [{"name": "Terminal 1", "lat": self.O[0], "lon": self.O[1]},
                     {"name": "Terminal 3", "lat": north[0], "lon": north[1]}]
        land = airport(*self.O, outline=box(self.O[0], self.O[1], 0.02), terminals=terminals,
                       between_terminals="the free test train")
        bus = {"more_stops": [("T1", "Terminal 1 stop", self.O[0], self.O[1])],
               "more_times": [("x0", "10:00:00", "10:00:00", "T1", 1, 0, 0), ("x0", "10:40:00", "10:40:00", "D", 2, 0, 0),
                              ("y0", "10:00:00", "10:00:00", "H", 1, 0, 0), ("y0", "10:10:00", "10:10:00", "T1", 2, 0, 0)]}
        start, hub = "%.4f,%.4f" % north, "%.4f,%.4f" % self.H
        res, txt = self.trip([land], "--origin", start, **bus)
        self.assertEqual(res["transit_only"]["terminal_train"], "the free test train")
        self.assertIn(" m to Terminal 1 stop; between terminals, take the free test train instead)", txt)
        res, txt = self.trip([land], "--origin", hub, dest=north, **bus)
        self.assertNotIn("terminal_train", res["transit_only"])
        self.assertEqual(res["transit_only"]["legs"][-1]["terminal_train"], "the free test train")
        self.assertIn(" to destination (between terminals: take the free test train instead)", txt)
        no_train = {k: v for k, v in land.items() if k != "between_terminals"}
        for place, origin, dest in ((land, "%.4f,%.4f" % self.O, self.D), (land, hub, self.O),   # one terminal only
                                    (no_train, start, self.D), (no_train, hub, north)):
            _res, txt = self.trip([place], "--origin", origin, dest=dest, **bus)
            self.assertIn("BASELINE transit only: leave by", txt)
            self.assertNotIn("between terminals", txt)
        res, _ = self.trip([land], "--origin", "%.4f,%.4f" % (self.H[0], self.H[1] - 0.03), dest=north, **bus)
        self.assertEqual(self.hub(res, "Hub stop")["legs"][-1]["terminal_train"], "the free test train")
        # a stop past the fence, next to Terminal 3, is a real walk from Terminal 1
        fence = dict(land, outline=box(self.O[0], self.O[1], 0.0103))
        street = {"more_stops": [("X", "Street stop", self.O[0] + 0.0106, self.O[1])],
                  "more_times": [("z0", "10:00:00", "10:00:00", "X", 1, 0, 0), ("z0", "10:40:00", "10:40:00", "D", 2, 0, 0)]}
        res, txt = self.trip([fence], "--origin", "%.4f,%.4f" % self.O, **street)
        self.assertEqual(res["transit_only"]["stop"], "Street stop")
        self.assertNotIn("between terminals", txt)

    def test_no_walk_off_when_the_trip_ends_there(self):
        hotel = (self.WALK_OFF[0]["lat"], self.WALK_OFF[0]["lon"])
        away = (hotel[0] + 0.012, hotel[1])   # 1.3 km past it
        bus = {"more_stops": [("X", "Hotel stop", hotel[0] + 0.006, hotel[1])],
               "more_times": [("x0", "10:00:00", "10:00:00", "H", 1, 0, 0), ("x0", "10:10:00", "10:10:00", "X", 2, 0, 0)]}
        land = airport(*self.O, walk_off=self.WALK_OFF)
        for dest, offered in ((hotel, 0), ((hotel[0] + 0.005, hotel[1]), 0), (away, 1)):
            res, txt = self.trip([land], dest=dest, **bus)
            self.assertEqual(len(res["pickup_place"]["walk_off"]), offered, dest)
            self.assertEqual("a walk away" in txt, bool(offered), dest)
        land = airport(*self.O, walk_off=self.WALK_OFF, outline=box(self.O[0], self.O[1], 0.03))
        res, txt = self.trip([land], dest=away, **bus)   # from one terminal to another: the walk would pass the door
        self.assertEqual((res["pickup_place"]["walk_off"], res["drop_off_place"]["fee"]), ([], 3.0))
        self.assertNotIn("a walk away", txt)

    def test_an_arriving_trip_gets_no_pickup_advice(self):
        res, txt = self.trip([airport(*self.D, walk_off=self.WALK_OFF, meet="level 1, door C")])
        self.assertEqual((res["drop_off_place"]["walk_off"], res["drop_off_place"]["meet"]), ([], None))
        self.assertNotIn("a walk away", txt)
        self.assertNotIn("where to meet", txt)

    def test_the_middle_of_the_airfield_is_not_a_terminal(self):
        far = lambda at: airport(at[0], at[1], outline=box(at[0], at[1], 0.02), walk_off=self.WALK_OFF,   # noqa: E731
                                 terminals=[{"name": "Terminal 1", "lat": at[0] + 0.01, "lon": at[1]}])
        for at, what, extra in ((self.O, "origin", ()), (self.D, "destination", ()), (self.O, "origin", ("--access", "car"))):
            res, txt = self.trip([far(at)], *extra)
            said = [w for w in res["warnings"] if "nearest terminal" in w]
            self.assertEqual(len(said), 1, res["warnings"])
            self.assertIn("the %s is on the land of Test Airport (TST), but 1." % what, said[0])
            self.assertIn("Terminal 1 %.5f,%.5f" % (at[0] + 0.01, at[1]), said[0])
            self.assertNotIn("a walk away", txt)   # the minutes start at a terminal
        res, _ = self.trip([airport(*self.O), airport(*self.D, name="Other")])
        self.assertFalse([w for w in res["warnings"] if "nearest terminal" in w])

    def test_an_old_amount_is_marked(self):
        fees = {"pickup": 5.0, "drop_off": 3.0}
        for dates, old in (({"as_of": "2025-10-16"}, False), ({"as_of": "2025-10-14"}, True),       # older than a year
                           ({"as_of": "2026-09-01", "until": "2026-10-14"}, True),                  # past its end date
                           ({"as_of": "2024-09-01", "until": "2026-10-15"}, False)):
            res, txt = self.trip([airport(*self.O, ride_fees=dict(fees, **dates))])
            self.assertEqual(res["pickup_place"]["may_have_changed"], old, dates)
            self.assertEqual("may have gone up" in txt, old, dates)

    def test_an_unknown_amount_is_said(self):
        plain, _ = self.trip([])
        res, txt = self.trip([airport(*self.O, ride_fees=None)])
        self.assertEqual(res["ride_all"]["cost"], plain["ride_all"]["cost"])
        self.assertIn("The amount is not known, so no price here includes it", txt)

    def test_no_line_for_a_trip_that_starts_elsewhere(self):
        res, txt = self.trip([airport(*FAR)])
        self.assertIsNone(res["pickup_place"])
        self.assertIsNone(res["drop_off_place"])
        self.assertNotIn("PICKUP", txt)

    def test_a_zone_surcharge_is_named_at_the_drop_off_only(self):
        res, txt = self.trip([zone(*self.D)])
        self.assertEqual((res["pickup_place"], res["drop_off_place"]["fee"]), (None, 4.0))
        self.assertIn("DROP-OFF  Overriver: Uber adds 4.00 CAD (no tax added) to a ride that ends there", txt)
        res, txt = self.trip([zone(*self.O)])
        self.assertEqual((res["pickup_place"], res["drop_off_place"]), (None, None))
        self.assertNotIn("Overriver", txt)

    def test_a_ride_to_an_airport_hub_pays_the_drop_off_fee(self):
        plain, _ = self.trip([])
        res, txt = self.trip([airport(*self.A)])
        self.assertAlmostEqual(self.hub(res, "Airport stop")["ride_cost"],
                               self.hub(plain, "Airport stop")["ride_cost"] + 3.0, places=2)
        self.assertAlmostEqual(self.hub(res, "Hub stop")["ride_cost"], self.hub(plain, "Hub stop")["ride_cost"])
        self.assertEqual((self.hub(res, "Airport stop")["place_fee"], self.hub(res, "Hub stop")["place_fee"]), (3.0, 0.0))
        self.assertIn("incl. 3.00 pickup or drop-off fee", txt)

    def test_the_fee_follows_the_stop_to_board_at(self):
        # two stops 150 m apart make one hub; only the one with the earlier bus is on the airport's land
        near = (self.H[0] + 0.00135, self.H[1])
        add = {"more_stops": [("N", "Gate stop", near[0], near[1])],
               "more_times": [("n0", "9:50:00", "9:50:00", "N", 1, 0, 0), ("n0", "10:05:00", "10:05:00", "D", 2, 0, 0)]}
        plain, _ = self.trip([], **add)
        res, _ = self.trip([airport(near[0], near[1], outline=box(near[0], near[1], 0.0005))], **add)
        self.assertEqual(self.hub(res, "Gate stop")["place_fee"], 3.0)
        self.assertAlmostEqual(self.hub(res, "Gate stop")["ride_cost"], self.hub(plain, "Gate stop")["ride_cost"] + 3.0,
                               places=2)

    def test_the_short_ride_to_an_airport_stop_names_its_fee(self):
        start = ("--origin", "%.4f,%.4f" % (self.H[0] + 0.0055, self.H[1]))   # 610 m from the stop, off airport land
        plain, _ = self.trip([], *start)
        res, txt = self.trip([airport(*self.H)], *start)
        self.assertAlmostEqual(res["transit_only"]["short_ride"]["cost"],
                               plain["transit_only"]["short_ride"]["cost"] + 3.0, places=2)
        line = next(x for x in txt.splitlines() if "instead of walking" in x)
        self.assertIn("CAD (incl. 3.00 pickup or drop-off fee), book by", line)

    def test_a_trip_from_across_the_border_pays_the_drop_off_fee(self):
        start = ("--region", "auto", "--origin", "43.0945,-79.0567")   # Niagara Falls, New York: the generic card
        info = lambda lat, lon, w: {"names": set(), "state": None, "country": "US" if lat < 43.2 else "CA"}   # noqa: E731
        with mock.patch.object(th, "reverse_place_info", side_effect=info):
            plain, _ = self.trip([], *start)
            res, txt = self.trip([airport(*self.D)], *start)
        self.assertIn("the origin is outside the region files' country", res["pricing"]["source"])
        self.assertAlmostEqual(res["ride_all"]["cost"], plain["ride_all"]["cost"] + 3.0, places=2)
        self.assertIn("DROP-OFF  Test Airport (TST): Uber adds 3.00 CAD", txt)

    def test_a_ride_that_skips_the_local_bus_names_its_fee(self):
        # a local bus to H, then the same 10:00 departure: riding to H is no faster, so it is one line, not an option
        local = {"more_stops": [("L", "Corner stop", self.O[0] + 0.001, self.O[1])],
                 "more_times": [("l0", "9:35:00", "9:35:00", "L", 1, 0, 0), ("l0", "9:50:00", "9:50:00", "H", 2, 0, 0)]}
        _, txt = self.trip([airport(*self.H)], **local)
        line = next(x for x in txt.splitlines() if "to Hub stop instead" in x)
        self.assertIn("CAD (incl. 3.00 pickup or drop-off fee), book by", line)

    def test_a_trip_to_the_airport_says_so(self):
        plain, _ = self.trip([])
        res, txt = self.trip([airport(*self.D)])
        self.assertAlmostEqual(res["ride_all"]["cost"], plain["ride_all"]["cost"] + 3.0)
        self.assertEqual(res["drop_off_place"]["fee"], 3.0)
        self.assertTrue(any(x.startswith("DROP-OFF") and "3.00 CAD" in x for x in txt.splitlines()), txt)

    def test_a_final_ride_from_an_airport_stop_pays_the_pickup_fee(self):
        # no stop near this destination: every plan ends with a ride, from the airport stop or from D
        far = (self.A[0] + 0.06, self.A[1] + 0.03)
        plain, _ = self.trip([], "--final-ride", "on", dest=far)
        res, _ = self.trip([airport(*self.A)], "--final-ride", "on", dest=far)
        cost = lambda r: {p["name"]: p["cost"] for p in r["finish_info"]["drop_points"]}   # noqa: E731
        self.assertAlmostEqual(cost(res)["Airport stop"], cost(plain)["Airport stop"] + 5.0, places=2)
        self.assertAlmostEqual(cost(res)["Dest stop"], cost(plain)["Dest stop"], places=2)

    def test_both_rides_of_a_plan_that_ends_with_a_ride_name_their_fee(self):
        far = (self.A[0] + 0.06, self.A[1] + 0.03)
        low = {"pickup": 1.0, "drop_off": 1.0, "as_of": "2026-02-22"}   # a higher fee would drop the plan
        drops = [airport(*self.D, ride_fees=low), airport(*self.A, name="Other", ride_fees=low)]
        for places, head in ((drops, "    final ride"), ([airport(*self.H, ride_fees=low)], " 1. ride")):
            _, txt = self.trip(places, "--final-ride", "on", dest=far)
            line = next(x for x in txt.splitlines() if x.startswith(head))
            self.assertIn("CAD (incl. 1.00 pickup or drop-off fee)", line)

    def test_driving_your_own_car_pays_no_ride_hail_fee(self):
        res, txt = self.trip([airport(*self.O, walk_off=self.WALK_OFF)], "--access", "car")
        self.assertIsNone(res["pickup_place"])
        self.assertNotIn("wait_save", res["ride_all"])
        self.assertNotIn("PICKUP", txt)

    def test_wait_and_save_is_shown_for_riding_all_the_way_only(self):
        res, txt = self.trip([])
        ra = res["ride_all"]
        self.assertEqual(ra["wait_save"], [round(0.7 * ra["cost"], 2), round(0.9 * ra["cost"], 2)])
        line = next(x for x in txt.splitlines() if x.startswith("BASELINE ride all the way"))
        self.assertIn("Wait & Save about %.0f to %.0f" % tuple(ra["wait_save"]), line)
        # a longer wait can miss the vehicle, so hub rides never quote it
        self.assertEqual(txt.count("Wait & Save"), 1)
        self.assertNotIn("wait_save", json.dumps(res["all_options"]))

    def test_wait_and_save_with_a_deadline_needs_an_earlier_booking(self):
        for when, said in ((("--arrive-by", "2026-10-15 12:00"), True), (("--depart", "2026-10-15 09:20"), False)):
            _, txt = self.trip([], when=when)
            line = next(x for x in txt.splitlines() if x.startswith("BASELINE ride all the way"))
            self.assertIn("Wait & Save about", line)
            self.assertEqual("(book it well before that time)" in line, said, line)

    def test_the_407_toll_is_printed_and_never_added_to_the_price(self):
        rate = dict(self.RATE, tax=0.13)
        plain, txt = self.trip([], ride_pricing=rate)
        self.assertNotIn("TOLL", txt)
        found = {"from": "Trafalgar Rd", "to": "Weston Rd", "km": 30.0, "toll": 20.0, "rates_year": 2026}
        ride = dt.timedelta(seconds=plain["ride_all"]["ride_s"])
        for when, start in ((("--depart", "2026-10-15 09:20"), dt.datetime(2026, 10, 15, 9, 25)),   # after the pickup wait
                            (("--arrive-by", "2026-10-15 12:00"), None)):
            with mock.patch.object(th, "ride_toll_407", return_value=dict(found)) as asked:
                res, txt = self.trip([], when=when, ride_pricing=rate)
            self.assertEqual(res["ride_all"]["toll_407"]["cost"], 22.60)
            line = next(x for x in txt.splitlines() if x.startswith("TOLL"))
            self.assertIn("(Trafalgar Rd to Weston Rd)", line)
            self.assertIn("about 23 CAD with tax", line)
            ends, at = asked.call_args[0][:2], asked.call_args[0][2]
            self.assertEqual(ends, (self.O, (43.701, -79.8)))
            if start:
                self.assertEqual(at, start)
                self.assertEqual(res["ride_all"]["cost"], plain["ride_all"]["cost"])
            else:   # timed when the ride starts, shortly before the deadline
                self.assertLess(abs((dt.datetime(2026, 10, 15, 12, 0) - at) - ride), dt.timedelta(minutes=10))
        with mock.patch.object(th, "ride_toll_407", side_effect=AssertionError("asked")):
            self.trip([], "--access", "car")   # your own car: drive_plan.py prices its tolls

    def test_the_toll_is_looked_up_where_the_ride_was_timed(self):
        table = lambda base, origin, points, to_origin=False: [(600.0, 9000.0)] * len(points)   # noqa: E731
        for routing, estimated in (("estimate", True), ("osrm", False)):
            with mock.patch.object(th, "ride_toll_407", return_value=None) as asked, \
                    mock.patch.object(th, "osrm_table", side_effect=table):
                self.trip([], "--routing", routing, "--osrm-url", "https://osrm.example")
            bases, guessed = asked.call_args[0][6:8]
            self.assertEqual((bases[0], guessed), ("https://osrm.example", estimated))

    def test_wait_and_save_stops_where_it_was_measured(self):
        for max_km, shown in ((10, False), (100, True)):
            rate = dict(self.RATE, wait_save=dict(self.RATE["wait_save"], max_km=max_km))
            res, txt = self.trip([], ride_pricing=rate)
            self.assertEqual(("wait_save" in res["ride_all"], "Wait & Save" in txt), (shown, shown), max_km)

    def test_wait_and_save_from_or_to_an_airport_has_its_own_range(self):
        for end in (self.O, self.D):
            ra = self.trip([airport(*end)])[0]["ride_all"]
            self.assertEqual(ra["wait_save"], [round(0.8 * ra["cost"], 2), round(0.95 * ra["cost"], 2)])
        ra = self.trip([zone(*self.D)])[0]["ride_all"]   # a zone across a river is not an airport
        self.assertEqual(ra["wait_save"], [round(0.7 * ra["cost"], 2), round(0.9 * ra["cost"], 2)])

    def test_no_ride_is_offered_between_two_points_of_one_airport(self):
        start = ("--origin", "%.4f,%.4f" % (self.H[0] + 0.005, self.H[1]))   # 560 m from the stop
        self.assertIn("short_ride", self.trip([], *start)[0]["transit_only"])
        land = airport(*self.H, outline=box(self.H[0], self.H[1], 0.01))     # the start and the stop are both inside
        res, txt = self.trip([land], *start)
        self.assertEqual(res["pickup_place"]["name"], land["name"])
        self.assertNotIn("short_ride", res["transit_only"])
        self.assertNotIn("instead of walking", txt)
        self.assertNotIn("short ride", txt)

    def test_no_wait_and_save_without_data(self):
        rate = {k: v for k, v in self.RATE.items() if k != "wait_save"}
        res, txt = self.trip([], ride_pricing=rate)
        self.assertNotIn("wait_save", res["ride_all"])
        self.assertNotIn("Wait & Save", txt)


TO_407 = ((43.498757, -79.855987), (43.8561, -79.3370))   # Milton to Markham: along the 407
OTTAWA = ((45.42, -75.70), (45.32, -75.67))
BASES = ["https://osrm.example"]


def route_reply(*steps):
    """An OSRM route: (ref, [(lat, lon), ...]) per step, 60 s and 1 km each."""
    return {"code": "Ok", "routes": [{"legs": [{"steps": [
        {"name": "", "ref": ref, "duration": 60.0, "distance": 1000.0,
         "geometry": {"coordinates": [[lon, lat] for lat, lon in pts]}} for ref, pts in steps]}]}]}


class Toll407(unittest.TestCase):
    OPTS = {"tz": "America/Toronto", "region": None}
    NOON = dt.datetime(2026, 11, 18, 12, 0)   # a Wednesday

    def toll(self, ends, reply):
        with mock.patch.object(dr.dc, "fetch_json", side_effect=reply) as fetch:
            return dr.ride_toll_407(ends[0], ends[1], self.NOON, self.OPTS), fetch.call_count

    def test_a_ride_far_from_the_407_asks_nothing(self):
        self.assertEqual(self.toll(OTTAWA, AssertionError("asked")), (None, 0))

    def test_a_long_ride_may_leave_its_straight_line_to_reach_the_407(self):
        # Guelph to Newmarket: the line passes 16 km from the nearest interchange, the fastest route uses the 407
        self.assertTrue(dr.ride_may_use_407((43.5448, -80.2482), (44.0592, -79.4613)))
        # a short ride just as far from it does not go there
        self.assertFalse(dr.ride_may_use_407((43.9000, -79.9900), (43.9300, -79.9500)))
        # but 9 km is near enough to ask (Square One to Port Credit)
        self.assertTrue(dr.ride_may_use_407((43.5931, -79.6424), (43.5505, -79.5872)))

    def test_the_toll_of_the_stretch_the_fastest_route_uses(self):
        ics = tolls.data()["etr407"]["interchanges"]
        on, off = ics[2], ics[6]
        line = [(on["lat"], on["lon"]), (off["lat"], off["lon"])]
        reply = route_reply(("RR 25", [TO_407[0], line[0]]), ("407 ETR", line), ("RR 3", [line[1], TO_407[1]]))
        got, asked = self.toll(TO_407, lambda url, **kw: reply)
        self.assertEqual((got["from"], got["to"], asked), (on["name"], off["name"], 1))
        self.assertAlmostEqual(got["km"], off["km"] - on["km"], places=1)
        self.assertEqual(got["rates_year"], 2026)
        self.assertGreater(got["toll"], 2.0)

    def test_two_stretches_are_added_up_without_the_camera_charge(self):
        ics = tolls.data()["etr407"]["interchanges"]
        pts = lambda *ns: [(ics[n]["lat"], ics[n]["lon"]) for n in ns]   # noqa: E731
        reply = route_reply(("407 ETR", pts(2, 4)), ("RR 5", pts(4, 8)), ("407 ETR", pts(8, 10)))
        got, _ = self.toll(TO_407, lambda url, **kw: reply)
        self.assertEqual((got["from"], got["to"]), (ics[2]["name"], ics[10]["name"]))
        parts = [tolls.price_407({"entry_km": ics[a]["km"], "exit_km": ics[b]["km"], "direction": "E"}, self.NOON, True)
                 for a, b in ((2, 4), (8, 10))]
        self.assertAlmostEqual(got["toll"], sum(p["toll"] for p in parts), places=2)

    def test_a_route_that_stays_off_the_407(self):
        got, asked = self.toll(TO_407, lambda url, **kw: route_reply(("401", list(TO_407))))
        self.assertEqual((got, asked), (None, 1))

    def test_a_failed_lookup_is_said_not_hidden(self):
        warnings = []
        with mock.patch.object(dr.dc, "fetch_json", side_effect=OSError("no network")):
            self.assertIsNone(th.ride_toll_407(TO_407[0], TO_407[1], self.NOON, "America/Toronto", None, warnings,
                                               BASES))
        self.assertEqual(len(warnings), 1)
        self.assertIn("could not check whether the ride's route uses the 407 ETR", warnings[0])

    def test_estimated_ride_times_say_the_toll_was_not_checked(self):
        for ends, said in ((TO_407, 1), (OTTAWA, 0)):
            warnings = []
            with mock.patch.object(dr.dc, "fetch_json", side_effect=AssertionError("asked")):
                self.assertIsNone(th.ride_toll_407(ends[0], ends[1], self.NOON, "America/Toronto", None, warnings,
                                                   BASES, estimated=True))
            self.assertEqual(len(warnings), said, warnings)
        self.assertEqual(warnings, [])

    def test_the_route_is_asked_from_the_server_that_timed_the_ride(self):
        asked = []

        def fetch(url, **kw):
            asked.append(url)
            return route_reply(("401", list(TO_407)))
        with mock.patch.object(dr.dc, "fetch_json", side_effect=fetch):
            th.ride_toll_407(TO_407[0], TO_407[1], self.NOON, "America/Toronto", None, [], BASES)
        self.assertEqual([u.startswith(BASES[0] + "/route/") for u in asked], [True])

    def test_the_line_says_whether_tax_is_in(self):
        for cost, said in ((70.15, "about 70 CAD with tax,"), (62.08, "about 62 CAD (no tax added),")):
            line = th.toll_407_line({"toll_407": {"from": "A", "to": "B", "toll": 62.08, "cost": cost}}, "CAD")[0]
            self.assertIn(said, line)
        self.assertEqual(th.toll_407_line({}, "CAD"), [])


class ShippedData(unittest.TestCase):
    """The fee places in the region files: Uber's Ontario terms of 2026-11-20 and OpenStreetMap outlines."""
    PLACES = {p["name"]: p for r in (GTHA, ONTARIO) for p in r["ride_fee_places"]}
    OTTAWA = next(a["pricing"] for a in ONTARIO["ride_pricing_areas"] if a["name"].startswith("Ottawa"))

    def test_every_place_is_complete(self):
        zones = [z for a in ONTARIO["ride_pricing_areas"] for z in a["pricing"].get("fee_places") or []]
        self.assertEqual(sorted(self.PLACES), ["Hamilton airport (YHM)", "London airport (YXU)", "Ottawa airport (YOW)",
                                               "Toronto Pearson (YYZ)"])
        for p in list(self.PLACES.values()) + zones:
            self.assertGreaterEqual(len(p["outline"]), 4, p["name"])
            self.assertNotEqual(p["outline"][0], p["outline"][-1], p["name"])
            fees = p["ride_fees"]
            self.assertRegex(fees["as_of"], r"^20\d\d-\d\d-\d\d$")
            self.assertIn("https://", fees["source"])
            self.assertTrue(all(0 < fees[k] < 20 for k in ("pickup", "drop_off") if k in fees), p["name"])
            self.assertIn("OpenStreetMap", p["outline_source"])

    def test_every_amount_matches_ubers_terms(self):
        """The terms of 2026-11-20 (sections 7, 8 and 19 to 23); Ottawa airport's minimum is from those of 2024-02-22."""
        fees = {n: (p["ride_fees"]["pickup"], p["ride_fees"]["drop_off"], p["ride_fees"].get("until"),
                    p.get("pickup_min_fare")) for n, p in self.PLACES.items()}
        self.assertEqual(fees, {"Toronto Pearson (YYZ)": (5.67, 5.03, None, None),
                                "Ottawa airport (YOW)": (4.92, 3.25, "2027-11-14", 9.67),
                                "Hamilton airport (YHM)": (3.00, 3.00, None, None),
                                "London airport (YXU)": (3.50, 3.50, None, None)})
        self.assertEqual({p["ride_fees"]["as_of"] for p in self.PLACES.values()}, {"2026-11-20"})
        city = {a["name"].split(" (")[0]: a["pricing"]["trip_fee"] for a in ONTARIO["ride_pricing_areas"]}
        self.assertEqual(city, {"London": 0.35, "Niagara": 0.25, "Hamilton": 0.35, "Kitchener-Waterloo": 0.40,
                                "Ottawa": 0.22, "Kingston": 0.28, "Windsor": 0.19, "Toronto": 0.35})

    def test_the_walk_from_pearsons_terminals(self):
        yyz = self.PLACES["Toronto Pearson (YYZ)"]
        self.assertEqual({t["name"]: (t["lat"], t["lon"]) for t in yyz["terminals"]},
                         {"Terminal 1": (43.67964, -79.61216), "Terminal 3": (43.68497, -79.62272)})
        self.assertEqual({n: w["min"] for n, w in yyz["walk_off"][0]["from"].items()}, {"Terminal 1": 25, "Terminal 3": 8})
        self.assertEqual(yyz["between_terminals"], "the free Terminal Link train")

    def test_who_is_at_a_terminal(self):
        for name, p in self.PLACES.items():
            self.assertTrue(p["terminals"], name)
            for t in p["terminals"]:
                self.assertTrue(th.in_outline(t["lat"], t["lon"], p["outline"]), name)
                self.assertEqual(th.off_terminal(p, t["lat"], t["lon"]), [], name)
        yyz = self.PLACES["Toronto Pearson (YYZ)"]
        self.assertEqual(th.off_terminal(yyz, 43.68699, -79.62139), [])                 # Terminal 3, door A
        self.assertEqual(len(th.off_terminal(yyz, 43.67822, -79.62880)), 2)             # what its name geocodes to
        self.assertEqual(th.off_terminal(None, 43.0, -79.0), [])

    def test_who_is_inside_pearson(self):
        yyz = self.PLACES["Toronto Pearson (YYZ)"]
        inside = {"Terminal 1": (43.67964, -79.61216), "Terminal 3": (43.68497, -79.62272),
                  "Terminal 3 arrivals, door A": (43.68699, -79.62139), "airport centre, as geocoders return it":
                  (43.67822, -79.62880)}
        outside = {"Four Points hotel": (43.69009, -79.62193), "Viscount station": (43.68972, -79.61593),
                   "Dixon Rd at Carlingview": (43.68860, -79.59270), "Malton GO": (43.70480, -79.63830)}
        for name, pt in inside.items():
            self.assertTrue(th.in_outline(pt[0], pt[1], yyz["outline"]), name)
        for name, pt in outside.items():
            self.assertFalse(th.in_outline(pt[0], pt[1], yyz["outline"]), name)
        for w in yyz["walk_off"]:   # a walk-off point on airport land would save nothing
            self.assertFalse(th.in_outline(w["lat"], w["lon"], yyz["outline"]), w["name"])
            self.assertEqual(set(w["from"]), {t["name"] for t in yyz["terminals"]})   # a way from every terminal
        for t in yyz["terminals"]:
            self.assertTrue(th.in_outline(t["lat"], t["lon"], yyz["outline"]), t["name"])

    def test_the_other_airports_and_gatineau(self):
        # each terminal, and the centre a geocoder returns for the airport's name
        for name, pts in (("Ottawa airport (YOW)", ((45.32204, -75.66737), (45.31892, -75.66830))),
                          ("Hamilton airport (YHM)", ((43.16310, -79.92631), (43.17085, -79.92754))),
                          ("London airport (YXU)", ((43.02855, -81.14868), (43.03236, -81.14876)))):
            for pt in pts:
                self.assertTrue(th.in_outline(pt[0], pt[1], self.PLACES[name]["outline"]), (name, pt))
        gatineau = self.OTTAWA["fee_places"][0]
        for name, pt, want in (("Hull", (45.4285, -75.7128), True), ("Aylmer", (45.3950, -75.8450), True),
                               ("Gatineau centre", (45.4765, -75.7013), True), ("Casino", (45.4480, -75.7260), True),
                               ("Parliament Hill", (45.4236, -75.7009), False), ("Rockcliffe", (45.4520, -75.6770), False),
                               ("Britannia", (45.3640, -75.8010), False), ("Orleans", (45.4700, -75.5170), False)):
            self.assertEqual(th.in_outline(pt[0], pt[1], gatineau["outline"]), want, name)

    def test_prices_from_the_shipped_files(self):
        t3, milton, parliament, hull = (43.68497, -79.62272), (43.498757, -79.855987), (45.4236, -75.7009), (45.4285, -75.7128)
        view = th.merge_regions(GTHA, [], milton[0], milton[1], [ONTARIO])
        card = th.with_fee_places(th.pricing_at(view, t3[0], t3[1], GTHA["ride_pricing"]), view)
        street = th.ride_cost(card, 30.0, 1800.0, ((43.69009, -79.62193), milton))
        self.assertAlmostEqual(th.ride_cost(card, 30.0, 1800.0, (t3, milton)) - street, 5.67 * 1.13)
        self.assertAlmostEqual(th.ride_cost(card, 30.0, 1800.0, (milton, t3)) - street, 5.03 * 1.13)
        view = th.merge_regions(ONTARIO, [], hull[0], hull[1], [ONTARIO])
        card = th.with_fee_places(th.pricing_at(view, parliament[0], parliament[1], ONTARIO["ride_pricing"]), view)
        cost = lambda *ends: th.ride_cost(card, 5.0, 600.0, ends)   # noqa: E731
        self.assertAlmostEqual(cost(parliament, hull) - cost(hull, parliament), 5.00 * 1.13)
        self.assertAlmostEqual(cost(hull, (45.4765, -75.7013)), cost(hull, parliament))   # within Gatineau: no surcharge

    def test_both_toronto_cards_agree(self):
        area = next(a["pricing"] for a in ONTARIO["ride_pricing_areas"] if "Toronto rate region" in a["pricing"]["label"])
        for key in ("base", "per_km", "per_min", "min_fare", "booking_fee_tiers", "trip_fee", "tax", "wait_save"):
            self.assertEqual(GTHA["ride_pricing"][key], area[key], key)
            self.assertEqual(GTHA["ride_pricing"][key], ONTARIO["ride_pricing"][key], key)
        ws = GTHA["ride_pricing"]["wait_save"]
        for low, high in (ws["range"], ws["airport_range"]):
            self.assertTrue(0.5 < low < high < 1.0)
        self.assertEqual(ws["max_km"], 90)   # the longest ride it was measured on was 88 km


if __name__ == "__main__":
    unittest.main()
