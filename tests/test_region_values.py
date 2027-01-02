"""The prices, timetable addresses and local notes kept in the region files: the January 2027 fares, the York Region,
Burlington and Grand River addresses, the Guelph to Owen Sound coach, Prince Edward County taxis, and the sentences
in the region notes that had gone out of date.

Offline: the region files as shipped, synthetic feeds, every network call mocked, a fixed clock.
Run: python -m unittest tests.test_region_values -v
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
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_engine import hms, make_feed, pin_clock, th  # noqa: E402

REGIONS = {r["id"]: r for r in th.load_regions()}
GTHA, ONTARIO = REGIONS["gtha"], REGIONS["ontario"]
ALL = th.merge_regions(GTHA, [ONTARIO], 43.6, -79.6)
JAN4 = dt.date(2027, 1, 4)   # a Monday
_CLOCK = pin_clock()
_TOLL = mock.patch.object(th, "ride_toll_407", return_value=None)   # the 407 check is tested in test_ride_fees.py


def setUpModule():
    _CLOCK.start()
    _TOLL.start()


def tearDownModule():
    _TOLL.stop()
    _CLOCK.stop()


class NoFares:   # journey_fare's net: flat fares only
    fares, fare_urls, stop_zone = {}, {}, [""]


def leg(agency, route, a, b, depart, feed=None):
    return {"type": "ride", "feed": feed or agency, "agency": agency, "route": route, "route_id": route, "from": a,
            "to": b, "depart": depart, "arrive": depart + 1200, "from_idx": 0, "to_idx": 0}


def fare(legs, payment="card"):
    """(total, [each part's fare]) for a journey on 2027-01-04 with the shipped prices and transfer rules."""
    total, cur, parts, complete = th.journey_fare(NoFares, legs, ALL["flat_fares"], payment, ALL.get("card_discount"),
                                                  ALL["transfer_rules"], JAN4)
    return total, [p["fare"] for p in parts]


def one(agency, payment, a="A", b="B"):
    return fare([leg(agency, "1", a, b, hms(10, 0))], payment)[0]


def region_feed(region, fid):
    return next((f for f in region["feeds"] if f["id"] == fid), None)


def zip_for(start, end):
    """A small daily feed at Burlington Terminal that runs from start to end."""
    p = os.path.join(tempfile.mkdtemp(), "f.zip")
    make_feed(p, [("A", "Terminal", 43.3255, -79.7990), ("B", "Plaza", 43.3600, -79.8200)], [("3", "ALL", "t1", "B")],
              [("t1", "10:10:00", "10:10:00", "A", 1, 0, 0), ("t1", "10:40:00", "10:40:00", "B", 2, 0, 0)],
              calendar=[("ALL", 1, 1, 1, 1, 1, 1, 1, start, end)])
    return p


def run_plan(region, args, feeds=None):
    """th.main on one test region, network mocked (`feeds`: url -> local file): the parsed --json result. When the
    planner stops because nothing runs at all, the same keys with the warnings it printed."""
    out, fetch = io.StringIO(), th.fetch_url
    with mock.patch.object(th, "load_regions", return_value=[region]), \
            mock.patch.object(th, "check_network", side_effect=lambda hosts, timeout=6: {h: "ok" for h in hosts}), \
            mock.patch.object(th, "fetch_url",
                              side_effect=lambda fid, url, *a, **k: (feeds or {}).get(url) or fetch(fid, url, *a, **k)), \
            redirect_stdout(out), redirect_stderr(io.StringIO()):
        try:
            th.main(args + ["--region", region["id"], "--routing", "estimate", "--final-ride", "off", "--no-discover",
                            "--json"])
        except SystemExit as e:
            return {"transit_only": None, "warnings": str(e).split("\nWARNING ")[1:]}
    return json.loads(out.getvalue())


def rides(res):
    """The transit legs of the plan that uses no ride."""
    return [x for x in (res["transit_only"] or {}).get("legs", []) if x["type"] == "ride"]


def ontario_with(*fids):
    """ontario.json with only these feeds, its box opened to the whole province."""
    r = dict(ONTARIO, id="t", feeds=[region_feed(ONTARIO, x) for x in fids])
    r["bbox"] = {"min_lat": 41.0, "max_lat": 47.0, "min_lon": -84.0, "max_lon": -74.0}
    return r


class JanuaryFares(unittest.TestCase):
    """What an adult pays from 2027-01-01, by the way they pay."""

    def test_miway_presto_went_up_and_cash_did_not(self):
        self.assertEqual([one("MiWay", p) for p in ("card", "contactless", "cash")], [3.65, 4.5, 4.5])

    def test_milton_is_4_50_on_board(self):
        self.assertEqual([one("Milton Transit", p) for p in ("card", "contactless", "cash")], [4.5, 4.5, 4.5])
        self.assertIn("app 3.85", GTHA["flat_fares"]["Milton Transit"]["note"])   # the app ticket did not change

    def test_milton_bus_then_miway_pays_both(self):
        legs = [leg("Milton Transit", "8", "Santa Maria across McLaughlin", "Thompson at Laurier", hms(10, 19)),
                leg("MiWay", "109", "Meadowvale Town Centre", "City Centre", hms(11, 0))]
        self.assertEqual(fare(legs), (8.15, [4.5, 3.65]))

    def test_every_up_express_pair_costs_a_bank_card_tap_the_presto_fare(self):
        pairs = {"Union|Pearson": 9.25, "Union|Weston": 5.02, "Bloor|Pearson": 5.02, "Union|Mount Dennis": 4.89,
                 "Mount Dennis|Pearson": 4.89, "Union|Bloor": 4.71, "Bloor|Weston": 4.71, "Bloor|Mount Dennis": 4.71,
                 "Mount Dennis|Weston": 4.71, "Weston|Pearson": 4.71}
        self.assertEqual(set(GTHA["flat_fares"]["UP Express"]["pairs"]), set(pairs))
        for pair, price in pairs.items():
            a, b = pair.split("|")
            self.assertEqual(one("UP Express", "contactless", a, b), price, pair)
            self.assertEqual(one("UP Express", "card", b, a), price, pair)
            self.assertGreater(one("UP Express", "cash", a, b), price, pair)   # a paper ticket still costs more

    def test_guelph_price_without_its_own_fare_card(self):
        self.assertEqual([one("Guelph Transit", p) for p in ("card", "contactless", "cash")], [3.5, 3.5, 3.5])
        two = [leg("Guelph Transit", "1", "A", "B", hms(10, 0)), leg("Guelph Transit", "2", "B", "C", hms(11, 20))]
        self.assertEqual(fare(two)[0], 3.5)
        late = [two[0], leg("Guelph Transit", "2", "B", "C", hms(11, 40))]   # past its 90 minutes
        self.assertEqual(fare(late)[0], 7.0)

    def test_fares_confirmed_unchanged_stay(self):
        for agency, card, tap, cash in (("TTC", 3.3, 3.3, 3.35), ("Brampton Transit", 3.55, 4.75, 4.75),
                                        ("Burlington Transit", 2.85, 3.75, 3.75), ("Oakville Transit", 3.5, 4.0, 4.0),
                                        ("Hamilton Street Railway", 2.85, 3.75, 3.75),
                                        ("York Region Transit", 4.24, 4.65, 4.65),
                                        ("Durham Region Transit", 3.84, 4.85, 4.85)):
            self.assertEqual([one(agency, p) for p in ("card", "contactless", "cash")], [card, tap, cash], agency)
        self.assertEqual(one("Barrie Transit", "cash"), 3.5)


class HowToPay(unittest.TestCase):
    def test_every_price_list_with_a_refused_payment_says_how_to_pay(self):
        for name, f in ALL["flat_fares"].items():
            refused = [k for k in ("card", "contactless", "cash") if k in f and f[k] is None]
            if refused:
                self.assertTrue(f.get("pay"), name)
                self.assertLessEqual(len(f["pay"].split()), 11, name)   # it prints beside the fare
            else:
                self.assertNotIn("pay", f, name)

    def test_operators_that_take_no_cash_say_so_and_keep_their_price(self):
        for name, price in (("Parkbus", 90.0), ("Megabus (Coach Canada)", 29.99), ("Grey Transit Route", 5.0)):
            self.assertIsNone(ONTARIO["flat_fares"][name]["cash"], name)
            self.assertEqual([one(name, p) for p in ("card", "contactless", "cash")], [price] * 3, name)


class TimetableAddresses(unittest.TestCase):
    def test_york_region_starts_at_the_address_that_answers(self):
        urls = region_feed(GTHA, "yrt")["urls"]
        self.assertEqual(urls[0], "https://tirs.yrt.ca/google/google_transit.zip")
        self.assertFalse([u for u in urls if "www.yrt.ca" in u])   # 404 since the move
        self.assertIn("https://files.mobilitydatabase.org/mdb-728/latest.zip", urls[1:])

    def test_burlington_is_in_the_plan_before_its_new_file_starts(self):
        """On 2027-01-04 the city's file and the newest mirror start on 2027-01-10: the kept older copy must cover
        the day. The stand-in files have the service dates of the real ones."""
        f = region_feed(GTHA, "burlington")
        spans = {"mdb-724-202608190054": ("20260830", "20261031"), "mdb-724-202611130205": ("20261101", "20270109")}
        feeds = {u: zip_for(*next((v for k, v in spans.items() if k in u), ("20270110", "20270306")))
                 for u in f["urls"]}
        region = dict(GTHA, id="t", feeds=[dict(f, coverage=None)])
        for day in ("2027-01-04", "2027-01-12"):
            res = run_plan(region, ["--origin", "43.3255,-79.7990", "--dest", "43.3600,-79.8200",
                                    "--depart", day + " 10:00"], feeds=feeds)
            self.assertEqual(len(rides(res)), 1, (day, res["warnings"]))
            self.assertFalse([w for w in res["warnings"] if "NO service" in w], day)

    def test_orangeville_keeps_both_addresses(self):
        self.assertEqual(len(region_feed(GTHA, "orangeville")["urls"]), 2)

    def test_a_file_that_is_over_names_the_agency_s_page(self):
        for fid, site in (("yrt", "https://yrt.ca/"), ("orangeville", "https://www.orangeville.ca/")):
            self.assertIn(site, region_feed(GTHA, fid)["ended_note"])


KITCHENER, WATERLOO = (43.4516, -80.4925), (43.4723, -80.5449)
GRT = "Grand River Transit"


class GrandRiverTransit(unittest.TestCase):
    def feeds_near(self, *pts):
        near = [(a, b, 1500.0) for a, b in pts]
        return [f["id"] for f in GTHA["feeds"] if not f.get("skip") and th.coverage_near(f["coverage"], near)]

    def test_buses_and_light_rail_are_used_in_waterloo_region(self):
        for pt in (KITCHENER, WATERLOO):
            self.assertEqual([x for x in self.feeds_near(pt) if x.startswith("grt")], ["grt", "grt-ion"])
        self.assertIn("grt", self.feeds_near((43.3601, -80.3144)))      # Cambridge: buses, the ION is not there yet
        self.assertNotIn("grt-ion", self.feeds_near((43.3601, -80.3144)))
        self.assertFalse([x for x in self.feeds_near((43.5931, -79.6426)) if x.startswith("grt")])   # Mississauga

    def test_every_stop_cell_is_inside_the_box(self):
        for fid in ("grt", "grt-ion"):
            f = region_feed(GTHA, fid)
            b, size = f["bbox"], f["coverage"]["cell_deg"]
            for c in f["coverage"]["cells"].split(";"):
                y, x = (int(v) * size for v in c.split(","))
                self.assertTrue(b["min_lat"] - size <= y <= b["max_lat"] and b["min_lon"] - size <= x <= b["max_lon"],
                                (fid, c))

    def test_each_has_a_mirror(self):
        for fid in ("grt", "grt-ion"):
            urls = region_feed(GTHA, fid)["urls"]
            self.assertIn("regionofwaterloo.ca", urls[0])
            self.assertIn("files.mobilitydatabase.org", urls[1])

    def test_one_fare_covers_bus_and_train_for_two_hours(self):
        for feed in ("Grand River Transit", "Grand River Transit ION"):
            for p in ("card", "contactless", "cash"):   # PRESTO and a bank tap are not taken: the cash price
                self.assertEqual(fare([leg(GRT, "301", "A", "B", hms(10, 0), feed)], p)[0], 4.0, (feed, p))
        bus = leg(GRT, "7", "A", "Kitchener City Hall", hms(10, 0), "Grand River Transit")
        for p in ("card", "cash"):
            ion = leg(GRT, "301", "Kitchener City Hall", "Waterloo Public Square", hms(11, 50), "Grand River Transit ION")
            self.assertEqual(fare([bus, ion], p), (4.0, [4.0, 0.0]), p)
            ion = dict(ion, depart=hms(12, 5))
            self.assertEqual(fare([bus, ion], p), (8.0, [4.0, 4.0]), p)   # 125 min after the first boarding


class OwenSoundBuses(unittest.TestCase):
    GUELPH = ["--origin", "43.5448,-80.2482", "--dest", "44.5680,-80.9430"]

    def test_guelph_to_owen_sound_runs_until_the_end_of_march(self):
        region = ontario_with("gost-guelph-owen-sound")
        for day, runs in (("2026-12-31", True), ("2027-01-04", True), ("2027-03-31", True), ("2027-04-01", False)):
            res = run_plan(region, self.GUELPH + ["--depart", day + " 10:00"])
            self.assertEqual(bool(rides(res)), runs, day)
            self.assertEqual(any("NO service" in w for w in res["warnings"]), not runs, day)

    def test_its_notes_say_it_can_end_early(self):
        out = io.StringIO()
        with redirect_stdout(out):
            th.main(["--timetable", "gost-guelph-owen-sound"])
        self.assertIn("2027-03-31", out.getvalue())
        self.assertIn("60 days' notice", out.getvalue())

    def test_owen_sound_to_wiarton_stays_out_after_december_and_says_to_phone(self):
        region = ontario_with("grey-transit-route-5")
        trip = ["--origin", "44.56867,-80.94154", "--dest", "44.74215,-81.14153"]
        self.assertTrue(rides(run_plan(region, trip + ["--depart", "2026-12-30 11:00"])))
        after = run_plan(region, trip + ["--depart", "2027-01-06 11:00"])
        self.assertFalse(rides(after))
        ended = [w for w in after["warnings"] if "NO service on 2027-01-06" in w]
        self.assertEqual(len(ended), 1, after["warnings"])
        self.assertTrue(ended[0].endswith("The bus may still run: phone 226-910-1001 before relying on it."), ended[0])
        # a Saturday inside its dates, and a day before it starts: no service, but nothing has ended
        for day in ("2026-12-19", "2026-08-31"):
            res = run_plan(region, trip + ["--depart", day + " 11:00"])
            self.assertTrue(any("NO service on " + day in w for w in res["warnings"]), day)
            self.assertFalse(any("may still run" in w and "NO service" in w for w in res["warnings"]), day)
        said = th.ride_area(ONTARIO, 44.74215, -81.14153)["note"]   # printed for a trip that starts or ends in Wiarton
        self.assertIn("may still run: phone 226-910-1001", said)
        out = io.StringIO()
        with redirect_stdout(out):
            th.main(["--timetable", "grey-transit-route-5"])
        self.assertIn("may still run after that: phone 226-910-1001", out.getvalue())


# by-law maximum from Picton, and the road distance from downtown Picton (OSRM, 2027-01-01)
PEC = (("Bloomfield", 20, 8.0), ("Lake on the Mountain", 25, 9.7), ("Glenora Ferry", 20, 9.9),
       ("Sandbanks gate", 30, 16.3), ("Wellington", 35, 18.4), ("Consecon", 60, 32.7), ("downtown Belleville", 60, 34.8),
       ("Belleville VIA", 70, 36.9), ("Napanee", 75, 35.5), ("Trenton", 80, 48.0), ("Kingston", 150, 83.1))


class PrinceEdwardCountyTaxis(unittest.TestCase):
    AREAS = {"Picton": (44.00771, -77.14117), "Sandbanks": (43.90631, -77.25031), "Wellington": (43.95215, -77.34911)}

    def price(self, place, km):
        area = th.ride_area(ONTARIO, *self.AREAS[place])
        return th.ride_cost(th.taxi_pricing(ONTARIO, area), km, 0)

    def test_price_from_picton_is_near_the_maximum(self):
        for name, top, km in PEC:
            p = self.price("Picton", km)
            self.assertLessEqual(p, top + 6, name)
            self.assertGreaterEqual(p, top * 0.79, name)

    def test_sandbanks_and_wellington_use_the_same_rate(self):
        for km in (2.0, 16.3, 99.5):
            self.assertEqual(len({round(self.price(x, km), 2) for x in self.AREAS}), 1, km)
        # Kingston to Sandbanks: at most 150 to Picton's fare plus 30; the old rate said about 111
        self.assertGreater(self.price("Sandbanks", 99.5), 150)
        self.assertLessEqual(self.price("Sandbanks", 99.5), 180)

    def test_the_taxis_shown_carry_the_current_maximums_and_the_pickup_rule(self):
        for place, pt in self.AREAS.items():
            shown = th.taxis_text(th.ride_area(ONTARIO, *pt))
            for name, top, _km in PEC:
                self.assertRegex(shown, r"%s %d\b" % (re.escape(name), top))
            self.assertIn("outside Picton adds", shown)
            self.assertNotIn("2023", shown)


def notes(name):
    with open(os.path.join(th.REGIONS_DIR, name), encoding="utf-8") as fh:
        return " ".join(fh.read().split())


class RegionNotes(unittest.TestCase):
    """What the notes tell a rider in January 2027."""

    def test_gtha_notes(self):
        t = notes("gtha.md")
        for gone in ("MiWay 3.50", "Milton 4.25", "fall 2026 have no trains", "end around 2026-10-31",
                     "unreachable on 2026-10-09", "weekends in fall 2026"):
            self.assertNotIn(gone, t)
        for need in ("MiWay 3.65 / 4.50 / 4.50", "Milton 4.50 cash", "www.orangeville.ca", "yrt.ca/news/service-changes",
                     "ION", "six-month"):
            self.assertIn(need, t)

    def test_ontario_notes(self):
        t = notes("ontario.md")
        for gone in ("ends 2026-12-17", "funded only to 2026-12-31", "ends 2026-12-26", "feed ends 2026-11-27",
                     "ends 2026-12-31 and needs", "about 2026-11-09", "35.20", "30.80", "CA$55.00"):
            self.assertNotIn(gone, t)
        for need in ("2027-03-31", "226-910-1001", "Sandbanks gate CA$30", "Wellington CA$35"):
            self.assertIn(need, t)


if __name__ == "__main__":
    unittest.main()
