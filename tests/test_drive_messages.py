"""Offline tests for what the driving planner says about tolls, totals, deadlines, traffic and airports: every
sentence has to agree with the routes listed above it. Routing, parking and trip_hubs are faked.

Run: python -m unittest discover -s tests -p test_drive_messages.py -v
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
import datetime as dt
import io
import json
import os
import re
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugins", "trip-planner", "skills", "trip-planner", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import drive_common as dc  # noqa: E402
import drive_plan as dp  # noqa: E402
import drive_route as drt  # noqa: E402
import tolls  # noqa: E402
import test_drive_plan as tdp  # noqa: E402
import test_drive_route as tdr  # noqa: E402

th = dc.th
MARKHAM = ["--dest", "%f,%f" % tdp.MARKHAM]
UNION = ["--dest", "%f,%f" % tdp.UNION]
NO_PR = ["--park-and-ride", "off"]
ETR = ["407 ETR", "Highway 407", "407 Express Toll Route"]
QEW_407 = tuple(tdr.ic("QEW / Hwy 403 (Burlington)")[k] for k in ("lat", "lon"))


def route_of(pieces, reverse=False):
    """The first route for a Valhalla trip made of (waypoints, road names, toll flag) pieces."""
    trip = tdr._valhalla_trip([(tdr.densify(pts), names, toll, 100.0) for pts, names, toll in pieces])
    fake = tdr.FakeFetch([(("valhalla",), trip)])
    depart = dt.datetime(2026, 10, 17, 10, 0)
    with mock.patch.object(dc, "fetch", side_effect=fake):
        r = drt.get_routes(pieces[0][0][0], pieces[-1][0][-1], depart, dict(tdr.OPTS), [])[0]
    return drt.reverse_for_return(r, depart, dict(tdr.OPTS)) if reverse else r


def bridge(name):
    b = next(b for b in tolls.data()["bridges"] if b["name"].startswith(name))
    return tuple(b["canada_side"]), tuple(b["us_side"])


class HighwaysNextToTheTollRoad(unittest.TestCase):
    """The routing engine flags a whole piece as tolled for one tolled edge, such as the ramp off the 407."""
    ON_407 = (tdr.etr_points(34.8, 0.0), ETR, True)
    TO_407 = ([tdr.MILTON, tdr.etr_points(34.8, 0.0)[0]], ["401"], False)

    def test_the_highway_taken_after_the_407_is_free(self):
        for name in (["QEW", "Queen Elizabeth Way"], ["403", "Highway 403"], ["400", "Highway 400"]):
            r = route_of([self.TO_407, self.ON_407, ([QEW_407, (43.22, -79.65), (43.17, -79.25)], name, True)])
            self.assertEqual(len(r["etr"]), 1)
            self.assertFalse(r["toll_unpriced"], name)
            self.assertFalse([n for n in r["notes"] if "unpriced" in n])

    def test_the_highway_taken_to_the_407_is_free(self):
        r = route_of([([(43.17, -79.25), (43.22, -79.65), QEW_407], ["QEW"], True),
                      (tdr.etr_points(0.0, 34.8), ETR, True)])
        self.assertFalse(r["toll_unpriced"])

    def test_another_toll_road_after_the_407_is_still_flagged(self):   # unchanged
        r = route_of([self.TO_407, self.ON_407, ([QEW_407, (43.22, -79.65), (43.17, -79.25)], ["I 190 South"], True)])
        self.assertTrue(r["toll_unpriced"])

    def test_a_flagged_highway_away_from_the_407_is_still_flagged(self):   # unchanged
        r = route_of([([(42.98, -81.25), (42.99, -81.0)], ["401"], False),
                      ([(42.99, -81.0), (43.0, -80.6)], ["401"], True)])
        self.assertTrue(r["toll_unpriced"])


class RoadsAtABorderBridge(unittest.TestCase):
    """The piece that leaves a listed crossing can carry the flag of the crossing's own plaza."""

    def crossing(self, name, road, ends, reverse=False):
        ca, us = bridge(name)
        pts = [(ca[0] + 0.01, ca[1] + 0.05), ca, us]
        out = (us[0] + 0.009, us[1] - 0.005)   # past the plaza
        pieces = [(pts + [out], None, True), ([out, ends], road, True)]
        return route_of(pieces, reverse)

    def test_free_interstates_past_the_bridge(self):
        for road in ("I 69 West", "I 94 West"):
            r = self.crossing("Blue Water", [road], (43.0, -82.51))
            self.assertEqual([b["name"] for b in r["bridges"]], ["Blue Water Bridge"])
            self.assertFalse(r["toll_unpriced"], road)
            self.assertTrue(r["has_tolls"])   # the bridge itself stays priced
        self.assertFalse(self.crossing("Thousand Islands", ["I 81 South"], (44.0, -75.9))["toll_unpriced"])

    def test_the_402_before_the_bridge(self):
        ca, us = bridge("Blue Water")
        gate = (ca[0] + 0.002, ca[1] + 0.012)
        r = route_of([([(42.98, -81.6), gate], ["402", "Highway 402"], True), ([gate, ca, us], None, True),
                      ([us, (42.97, -82.46)], ["Pine Grove Avenue"], False)])
        self.assertEqual(len(r["bridges"]), 1)
        self.assertFalse(r["toll_unpriced"])

    def test_interstate_190_past_the_bridge_is_still_flagged(self):   # unchanged: it has tolls of its own
        r = self.crossing("Lewiston", ["I 190 South"], (43.09, -78.99))
        self.assertTrue(r["bridges"])
        self.assertTrue(r["toll_unpriced"])

    def test_free_roads_never_list_a_road_with_tolls(self):   # a guard on the data
        for b in tolls.data()["bridges"]:
            self.assertFalse(set(b.get("free_roads") or []) & {"I-90", "I-190"}, b["name"])


class GrandIsland(unittest.TestCase):
    """New York charges for driving onto Grand Island, whether or not the engine marks that piece."""
    NORTH = [(43.15, -79.03), (43.09, -78.99), (43.07441, -78.99093), (43.06342, -78.99092), (43.03, -78.98)]

    def notes(self, r):
        return [n for n in r["notes"] if "Grand Island" in n]

    def test_the_bridge_onto_the_island_is_flagged(self):
        r = route_of([(self.NORTH, ["I 190 South"], False)])
        self.assertTrue(r["toll_unpriced"])
        self.assertTrue(r["has_tolls"])
        self.assertEqual(len(self.notes(r)), 1)
        self.assertTrue(self.notes(r)[0].startswith("unpriced toll: "))

    def test_leaving_the_island_is_free_and_the_way_back_is_charged(self):
        off = [(list(reversed(self.NORTH)), ["I 190 North"], False)]
        self.assertFalse(route_of(off)["toll_unpriced"])
        back = route_of(off, reverse=True)
        self.assertTrue(back["toll_unpriced"])
        self.assertEqual(len(self.notes(back)), 1)

    def test_a_road_round_the_island_is_not_charged(self):
        r = route_of([([(43.12, -79.03), (43.09, -78.90), (43.03, -78.90)], ["NY 62"], False)])
        self.assertFalse(r["toll_unpriced"])


class ParkAndRideDays(unittest.TestCase):
    """trip_hubs counts a next-day time from base_date; the lines name the day when it is not the drive's."""
    DAY = dt.date(2026, 10, 15)

    def lines(self, base, leave, board, arrive, backup=None):
        h = tdp.hub("Milton GO", 4.9, leave, arrive, 10.33, 0.79, board=board, backup=backup)
        res = {"access": "car", "warnings": [], "pareto": [h], "others": [], "hubs_with_service": 1}
        if base:
            res["base_date"] = base
        ctx = {"day": self.DAY, "drive_leave": dt.datetime(2026, 10, 15, 0, 1), "safety_min": 5}
        with mock.patch.object(th, "plan", return_value=res):
            pr = dp.park_and_ride(tdp.MILTON, tdp.UNION, dt.datetime(2026, 10, 15, 1), True, 0.16, 3.0, 9.42, 18.0, [],
                                  30, ctx=ctx)
        return pr, "\n".join(dp.pr_lines(dict(pr, trigger="test"), {"mode": "arrive_by"}))

    def test_times_counted_from_the_evening_before(self):
        back = {"book_by": tdp.H(22, 40), "board": tdp.H(22, 55), "arrive": tdp.H(24, 5), "route": "Bus 21"}
        pr, text = self.lines("2026-10-14", tdp.H(23, 8), tdp.H(23, 25), tdp.H(24, 45), back)
        self.assertIn("leave by 23:08 (Wed 14 Oct), board GO Transit LW", text)
        self.assertIn("at 23:25 (Wed 14 Oct), arrive 00:45", text)
        self.assertIn("backup: leave by 22:40 (Wed 14 Oct) for Bus 21 at 22:55 (Wed 14 Oct), arrive 00:05", text)
        self.assertNotIn("+1d", text)
        self.assertEqual(pr["options"][0]["leave_later_min"], -53)   # 23:08 the day before against 00:01

    def test_the_morning_after_the_day_of_the_drive(self):
        pr, text = self.lines("2026-10-15", tdp.H(23, 8), tdp.H(23, 25), tdp.H(24, 45))
        self.assertIn("leave by 23:08, board", text)
        self.assertIn("arrive 00:45 (Fri 16 Oct)", text)

    def test_without_base_date_no_day_is_named(self):   # unchanged
        pr, text = self.lines(None, tdp.H(0, 8), tdp.H(0, 20), tdp.H(24, 45))
        self.assertIn("leave by 00:08, board", text)
        self.assertIn("arrive 00:45 (+1d)", text)

    def test_same_day_times_stay_plain(self):   # unchanged
        for base in (None, "2026-10-15"):
            _, text = self.lines(base, tdp.H(0, 8), tdp.H(0, 20), tdp.H(0, 55))
            self.assertRegex(text, "leave by 00:08, board GO Transit LW .* at 00:20, arrive 00:55\n")


def plan_at(now, *argv, **kw):
    with tdp.at_now(now):
        return tdp.run(*tdp.BASE, *argv, **kw)


def trade_text(text):
    """The TRADE-OFF paragraph as one line."""
    return " ".join(re.search(r"TRADE-OFF(.*?)\nARRIVAL", text, re.S).group(1).split())


class RouteRuledOut(unittest.TestCase):
    """A route that is listed but cannot be taken is named in TRADE-OFF with the reason."""
    ARGS = MARKHAM + NO_PR + ["--arrive-by", "2026-10-14 09:00"]

    def test_toll_free_route_too_late(self):
        res, _ = plan_at(tdp.NOW, *self.ARGS)
        a, b = res["routes"]
        self.assertEqual((a["label"], b["label"]), ("fastest", "toll-free"))
        now = b["leave_by"] + (a["leave_by"] - b["leave_by"]) / 2   # B has gone, A has not
        res, text = plan_at(now, *self.ARGS)
        a, b = res["routes"]
        got = trade_text(text)
        self.assertNotIn("Every route found has tolls", got)
        self.assertIn("B (toll-free) is ruled out: you needed to leave by %s" % dc.fmt_clock(b["leave_by"]), got)
        self.assertIn("A costs %s more than it" % dc.money(res["trade_off"]["ruled_out"]["extra_cost"]), got)
        self.assertIn("take A (fastest)", got)
        self.assertEqual(res["trade_off"]["ruled_out"]["letter"], "B")
        self.assertAlmostEqual(res["trade_off"]["ruled_out"]["extra_cost"], a["money"] - b["money"], delta=0.011)

    def items(self):
        toll = {"label": "fastest", "has_tolls": True, "etr": [{"km": 40}]}
        free = {"label": "toll-free", "has_tolls": False, "etr": []}
        return [{"letter": "A", "route": toll, "money": 60.0, "time_s": 3600},
                {"letter": "B", "route": free, "money": 20.0, "time_s": 5400}]

    def test_toll_free_route_without_a_charging_plan(self):
        a, b = self.items()
        text = dp.trade_off([a], 30.0, True, ruled_out=[(b, "its charging could not be planned")])["text"]
        self.assertIn("B (toll-free) is ruled out: its charging could not be planned. A costs $40.00 more than it.",
                      text)

    def ev_plan(self, no_charging_for):
        """A drive to Grand Bend with a fake charging planner that fails for the 'fastest' or 'toll-free' route."""
        kms = []

        def plan_charging(poly, km, *a, **k):
            kms.append(km)   # the toll-free route is the longer one
            bad = (km > min(kms) + 1) == (no_charging_for == "toll-free")
            return {"needed": bad, "feasible": not bad, "arrive_soc": 0.4, "extra_s": 0, "public_cost": 0.0,
                    "stops": [], "kwh_used": 40.0, "kwh_100km": 19.0, "home_energy_cost": 3.0, "notes": [],
                    "dest_chargers": [], "source": "NLR"}
        evm = types.ModuleType("ev_charging")
        evm.car_profile = lambda *a, **k: {"name": "Test EV", "connectors": {"CCS"}}
        evm.plan_charging = plan_charging
        with tdp.Env(), tdp.at_now(tdp.NOW), mock.patch.dict(sys.modules, {"ev_charging": evm}):
            res = dp.plan(tdp.args_for(*tdp.BASE, "--dest", "%f,%f" % tdp.GRAND_BEND, *NO_PR, "--depart",
                                       "2026-10-14 08:00", "--vehicle", "ev", "--soc", "75", "--temp-c", "4"))
            return res, trade_text(dp.render(res))

    def test_plan_with_a_toll_free_route_that_cannot_charge(self):
        res, got = self.ev_plan("toll-free")
        self.assertEqual(res["recommended"], "A")
        self.assertNotIn("Every route found has tolls", got)
        self.assertIn("B (toll-free) is ruled out: its charging could not be planned", got)

    def test_plan_with_a_fastest_route_that_cannot_charge(self):
        res, got = self.ev_plan("fastest")
        self.assertEqual(res["recommended"], "B")
        self.assertNotIn("No tolls on the fastest route", got)
        self.assertIn("The fastest route, A, is ruled out: its charging could not be planned", got)

    def test_fastest_route_ruled_out(self):
        a, b = self.items()
        text = dp.trade_off([b], 30.0, True, ruled_out=[(a, "its charging could not be planned")])["text"]
        self.assertIn("The fastest route, A, is ruled out: its charging could not be planned. B has no tolls.", text)
        self.assertNotIn("No tolls on the fastest route", text)

    def test_only_toll_routes_found(self):   # unchanged
        a, _ = self.items()
        self.assertIn("Every route found has tolls.", dp.trade_off([a], 30.0, True)["text"])


class TooLateForEveryRoute(unittest.TestCase):
    ARGS = MARKHAM + NO_PR + ["--arrive-by", "2026-10-14 09:00"]

    def late(self, minutes, *extra):
        res, _ = plan_at(tdp.NOW, *self.ARGS, *extra)
        last = max(r["leave_by"] for r in res["routes"])
        now = last + dt.timedelta(minutes=minutes)
        return last, now, plan_at(now, *self.ARGS, *extra)

    def test_latest_time_and_first_to_arrive(self):
        last, now, (res, text) = self.late(20)
        a, b = res["routes"]
        self.assertLess(b["leave_by"], a["leave_by"])
        self.assertEqual(res["recommended"], "A")   # the 407 gets there first; before, the toll-free one was named
        self.assertIn("the latest was %s, on route A" % dc.fmt_clock(last), text)
        self.assertNotIn("even the fastest route needed you to leave by", text)
        got = trade_text(text)
        self.assertIn("take A (fastest), the first to get there", got)
        self.assertNotIn("lets you leave", got)

    def test_how_late_each_route_would_be(self):
        last, now, (res, text) = self.late(20)
        note = next(w for w in res["warnings"] if w.startswith("leaving now"))
        rest = (res["arrival"]["walk_min"] + 2) * 60   # the fake lot takes 2 minutes to find
        for r in res["routes"]:
            slower = (tdp.peak(now) + 0.4) / (tdp.peak(r["leave_by"]) + 0.4)   # the traffic at the new start
            door = now + dt.timedelta(seconds=r["plan_s"] * slower + rest)
            late = -(-(door - res["deadline"]).total_seconds() // 60)
            self.assertIn("%s %s late" % (r["letter"], dc.fmt_dur(late * 60)), note.split("; on a typical")[0])
        self.assertRegex(text, r"That time has passed: leave now and you are 15 min late by the allow time, \S.* on a "
                               r"typical drive\.")

    def test_within_the_spare_minutes_is_on_time(self):
        _, _, (res, text) = self.late(2)
        self.assertIn("A on time", next(w for w in res["warnings"] if w.startswith("leaving now")))
        self.assertIn("That time has passed: leave now and you are on time.", text)

    def test_a_deadline_long_gone_is_a_wrong_date(self):   # no lateness in days
        res, text = plan_at(dt.datetime(2026, 10, 20, 12, 0), *self.ARGS)
        self.assertNotIn("leaving now", text)
        self.assertIn("every leave-by time has passed", text)

    def test_in_time_says_none_of_it(self):   # unchanged
        res, text = plan_at(tdp.NOW, *self.ARGS)
        for s in ("has passed", "leaving now", "ruled out"):
            self.assertNotIn(s, text)


class TotalsSayWhatTheyCount(unittest.TestCase):
    def test_one_way_and_round_trip(self):
        args = MARKHAM + NO_PR + ["--depart", "2026-10-14 08:00"]
        res, text = plan_at(tdp.NOW, *args)
        for r in res["routes"]:
            self.assertIn("fuel and tolls ~%s" % dc.money(r["money"]), text)
        self.assertNotRegex(text, r"\btotal ~")
        self.assertEqual(text.count("parking is extra"), 1)
        res, text = plan_at(tdp.NOW, *args, "--round-trip", "--stay-hours", "3")
        for r in res["routes"]:
            self.assertIn("round trip fuel and tolls ~%s" % dc.money(r["money"]), text)
        self.assertEqual(text.count("parking is extra"), 1)

    def test_electric_car(self):
        _, text = plan_at(tdp.NOW, *MARKHAM, *NO_PR, "--depart", "2026-10-14 08:00", "--vehicle", "ev")
        self.assertIn("energy and tolls ~$", text)
        self.assertIn("costs are energy and tolls; parking is extra", text)
        self.assertNotIn("fuel and tolls", text)


def one_way_toll_bridge(etr_km, priced=True):
    """fake drive_route: no toll on the way there on the second route (or any), a bridge tolled on the way back."""
    m = tdp.fake_drive_route()
    base_get, base_back = m.get_routes, m.reverse_for_return

    def get_routes(o, d, depart, opts, warnings, arrive_at=None):
        a, b = base_get(o, d, depart, opts, warnings, arrive_at)
        if not etr_km:
            a.update(etr=[], has_tolls=False, toll_407_transponder=0.0, toll_407_camera=0.0)
            b["label"] = "alternative"
        return [a, b]

    def reverse_for_return(route, depart, opts):
        r = base_back(route, depart, opts)
        if not priced:
            r.update(toll_unpriced=True, has_tolls=True, _toll_known=[{"name": "the Test Island toll", "check": "x.ca"}],
                     notes=["unpriced toll: this route pays the Test Island toll, which is not priced here; check x.ca"])
            return r
        r.update(bridges=[{"name": "Test Bridge", "cad": 9.5, "text": "C$9.50"}], toll_other_cad=9.5, has_tolls=True)
        return r
    m.get_routes, m.reverse_for_return = get_routes, reverse_for_return
    return m


class TollOnTheWayBack(unittest.TestCase):
    ARGS = MARKHAM + NO_PR + ["--depart", "2026-10-14 08:00"]

    def plan(self, etr_km, *extra, priced=True):
        with tdp.Env(), tdp.at_now(tdp.NOW), mock.patch.dict(sys.modules, {
                "drive_route": one_way_toll_bridge(etr_km, priced)}):
            res = dp.plan(tdp.args_for(*tdp.BASE, *self.ARGS, *extra))
            return res, dp.render(res)

    def test_without_407_when_the_way_back_has_a_toll(self):
        res, text = self.plan(40, "--round-trip", "--stay-hours", "3")
        self.assertEqual([r["label"] for r in res["routes"]], ["fastest", "without 407"])
        self.assertNotIn("toll-free", text.lower())

    def test_no_tolls_only_for_the_way_there(self):
        res, text = self.plan(0, "--round-trip", "--stay-hours", "3")
        got = trade_text(text)
        self.assertNotIn("No tolls on the fastest route.", got)
        self.assertIn("No tolls on the fastest route on the way there, but its way back pays $9.50", got)

    def test_a_toll_without_a_price_on_the_way_back(self):
        res, text = self.plan(40, "--round-trip", "--stay-hours", "3", priced=False)
        got = trade_text(text)
        self.assertIn(", tolls not priced).", got)
        self.assertNotIn("plus tolls not priced here", got)   # both routes pay it
        self.assertEqual(text.count("unpriced toll: this route pays the Test Island toll"), 2)
        _res, text = self.plan(0, "--round-trip", "--stay-hours", "3", priced=False)
        self.assertIn("its way back has tolls not counted here", trade_text(text))

    def test_too_late_with_a_toll_on_one_way_back(self):
        a, b = ({"letter": x, "money": m, "now_s": s, "route": {}, "back": {"toll_unpriced": x == "A"}}
                for x, m, s in (("A", 20.0, 1800), ("B", 10.0, 2400)))
        self.assertIn("for $10.00 more, plus tolls not priced here.", dp.too_late_text([a, b], a, "fastest", {}))
        b["back"] = {"toll_unpriced": True, "_toll_known": [{"name": "x"}]}
        a["back"] = dict(b["back"])
        self.assertIn("for $10.00 more.", dp.too_late_text([a, b], a, "fastest", {}))

    def test_one_way_is_toll_free(self):   # unchanged
        res, text = self.plan(40)
        self.assertEqual([r["label"] for r in res["routes"]], ["fastest", "toll-free"])
        self.assertIn("No tolls on the fastest route.", trade_text(self.plan(0)[1]))

    def test_round_trip_without_any_toll(self):   # unchanged
        res, _ = plan_at(tdp.NOW, *self.ARGS, "--round-trip", "--stay-hours", "3")
        self.assertEqual(res["routes"][1]["label"], "toll-free")


class LiveOrTypicalTraffic(unittest.TestCase):
    def plan(self, now):
        fake = tdr.FakeFetch([(("avoid=tollRoads",), tdr.tomtom_reply(False)),
                              (("api.tomtom.com",), tdr.tomtom_reply())])

        def fetch(url, **kw):
            return tdp.fetch_stub(url) if "fueltypesall" in url else fake(url, **kw)
        with tdp.Env(), tdp.at_now(now), mock.patch.dict(sys.modules, {"drive_route": drt}), \
                mock.patch.object(dc, "fetch", side_effect=fetch), mock.patch.dict(os.environ, {"TOMTOM_API_KEY": "K"}):
            res = dp.plan(tdp.args_for("--origin", "%f,%f" % tdr.MILTON, "--dest", "%f,%f" % tdr.MARKHAM, "--weather",
                                       "clear", "--incidents", "off", *NO_PR, "--depart", "2026-10-14 07:30"))
            return res, dp.render(res)

    def test_a_later_departure_is_typical_traffic(self):
        res, text = self.plan(tdp.NOW)   # four days before
        self.assertEqual(set(r["traffic"] for r in res["routes"]), {"typical"})
        self.assertNotIn("TomTom live traffic", text)
        self.assertIn("ROUTING    TomTom typical traffic for the time of the trip, not live", text)

    def test_leaving_now_is_live_traffic(self):   # unchanged
        res, text = self.plan(dt.datetime(2026, 10, 14, 7, 28))
        self.assertEqual(set(r["traffic"] for r in res["routes"]), {"live"})
        self.assertIn("ROUTING    TomTom live traffic", text)


class StoredFuelPrice(unittest.TestCase):
    def price(self, today=None, fetch=OSError("offline")):
        w, kw = [], {"today": today} if today else {}
        reply = {"side_effect": fetch} if isinstance(fetch, Exception) else {"return_value": fetch}
        with mock.patch.object(dc, "fetch", **reply):
            p = dp.fuel_price(43.5, -79.85, "regular", w, **kw)
        return p, " ".join(w)

    def test_age_and_what_to_do(self):
        day = dt.date.fromisoformat(dp.costs()["fuel"]["fallback"]["date"])
        _, w = self.price(day + dt.timedelta(days=37))
        self.assertIn("week of %s, now 5 weeks old: pass --fuel-price for today's price" % day, w)
        _, w = self.price(day + dt.timedelta(days=8))
        self.assertIn("now 1 week old", w)
        _, w = self.price(day + dt.timedelta(days=2))
        self.assertIn("under a week old", w)
        _, w = self.price(day + dt.timedelta(days=14), fetch=b"Date,Nothing\n")   # a file without the price
        self.assertIn("now 2 weeks old: pass --fuel-price", w)

    def test_the_plan_counts_from_its_own_clock(self):
        day = dt.date.fromisoformat(dp.costs()["fuel"]["fallback"]["date"])
        now = dt.datetime.combine(day + dt.timedelta(days=70), dt.time(12))
        with tdp.Env(), tdp.at_now(now), mock.patch.object(dc, "fetch", side_effect=OSError("offline")):
            res = dp.plan(tdp.args_for(*tdp.BASE, *MARKHAM, *NO_PR))
        self.assertTrue([w for w in res["warnings"] if "now 10 weeks old: pass --fuel-price" in w])

    def test_stored_price_is_the_december_survey(self):
        fb = dp.costs()["fuel"]["fallback"]
        self.assertGreaterEqual(fb["date"], "2026-12-21")
        self.assertIn(fb["date"], fb["basis"])

    def test_survey_price_has_no_age_note(self):   # unchanged
        p, w = self.price(fetch=tdp.FUEL_CSV.encode("utf-8"))
        self.assertAlmostEqual(p["per_l"], 1.876)
        self.assertEqual(w, "")


class AirportPoints(unittest.TestCase):
    """An airport looked up by name lands on the airfield, more than a kilometre from the doors."""
    FIELD = (43.67822, -79.62880)   # where the geocoder puts Toronto Pearson

    def notes(self, origin, dest):
        with tdp.Env(), tdp.at_now(tdp.NOW):
            res = dp.plan(tdp.args_for("--origin", "%f,%f" % origin, "--dest", "%f,%f" % dest, "--weather", "clear",
                                       "--incidents", "off", *NO_PR, "--depart", "2026-10-14 08:00"))
        return [w for w in res["warnings"] if "nearest terminal" in w]

    def test_destination_and_origin(self):
        for ends, what in (((tdp.MILTON, self.FIELD), "the destination is on the land of"),
                           ((self.FIELD, tdp.MILTON), "the origin is on the land of")):
            got = self.notes(*ends)
            self.assertEqual(len(got), 1, what)
            self.assertIn(what, got[0])
            self.assertIn("0.9 km from the nearest terminal", got[0])
            self.assertIn("rerun with the terminal's lat,lon: Terminal 1 43.67964,-79.61216; "
                          "Terminal 3 43.68497,-79.62272", got[0])

    def test_terminals_hotels_and_other_places(self):   # unchanged
        for p in ((43.67964, -79.61216), (43.68497, -79.62272),   # the terminals
                  (43.68645, -79.61976),                         # the hotel at Terminal 3
                  (43.69036, -79.62181), (43.68978, -79.61477), (43.68704, -79.60375),   # hotels across the road
                  (45.31892, -75.66830), (43.03236, -81.14876),  # Ottawa and London airports, by name
                  tdp.UNION):
            self.assertEqual(self.notes(tdp.MILTON, p), [], p)


class TimeOptions(unittest.TestCase):
    def refused(self, *argv):
        err = io.StringIO()
        with tdp.Env(), tdp.at_now(tdp.NOW), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as c:
                dp.plan(tdp.args_for(*tdp.BASE, *MARKHAM, *NO_PR, *argv))
        return str(c.exception)

    def test_depart_with_arrive_by(self):
        self.assertEqual(self.refused("--depart", "2026-10-14 08:00", "--arrive-by", "2026-10-14 09:00"),
                         "give --depart or --arrive-by, not both")

    def test_depart_now_is_the_default(self):
        res, _ = plan_at(tdp.NOW, *MARKHAM, *NO_PR, "--depart", "now", "--arrive-by", "2026-10-14 09:00")
        self.assertEqual(res["mode"], "arrive_by")

    def test_each_alone(self):   # unchanged
        for opt, mode in (("--depart", "depart"), ("--arrive-by", "arrive_by")):
            self.assertEqual(plan_at(tdp.NOW, *MARKHAM, *NO_PR, opt, "2026-10-14 09:00")[0]["mode"], mode)


if __name__ == "__main__":
    unittest.main()
