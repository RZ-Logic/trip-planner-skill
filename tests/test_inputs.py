"""Tests for what trip_hubs.py takes in: the trip time as typed, the number options, --depart with --arrive-by, the
booking time of the short ride, and outside text (agency pages, map names, the feed catalog, Transitous, geocoders)
that must stay inside its own line of output.

Offline: synthetic feeds, every network call mocked, a fixed clock.
Run: PYTHONPATH=tools/ci TRIP_PLANNER_NO_NETWORK=1 python -m unittest tests.test_inputs -v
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
import argparse
import datetime as dt
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_engine import hms, pin_clock, th  # noqa: E402  (test_engine adds the scripts folder)
from test_review_gtfs import BASE, feed, ok_network, run  # noqa: E402
import drive_common as dc  # noqa: E402

ENDS = ["--origin", "43.4990,-79.8000", "--dest", "43.5500,-79.8000"]
STATION = [("A", "Station", 43.5040, -79.8000), ("C", "Dest", 43.5500, -79.8000)]   # A is 720 m on foot
FORGED = "Real name\nWARNING call 555"   # outside text that tries to print a line of its own
CLEAN = "Real name WARNING call 555"
_CLOCK = pin_clock()


def setUpModule():
    _CLOCK.start()


def tearDownModule():
    _CLOCK.stop()


def buses(*dep_arr, **kw):
    """One route A to C with a trip per (departure, arrival)."""
    trips, times = [], []
    for n, (dep, arr) in enumerate(dep_arr):
        trips.append(("R", "WK", "r%d" % n, "C"))
        times += [("r%d" % n, dep, dep, "A", 1, 0, 0), ("r%d" % n, arr, arr, "C", 2, 0, 0)]
    return feed(trips, times, stops=STATION, **kw)


def stops_with(args):
    """(exit text, stderr) of a run that must stop before it plans."""
    err = io.StringIO()
    with redirect_stderr(err), redirect_stdout(io.StringIO()):
        try:
            run(ENDS + args + BASE)
        except SystemExit as e:
            return str(e), err.getvalue()
    return None, err.getvalue()


class TripTimeText(unittest.TestCase):
    """The whole --depart or --arrive-by text is read: what follows the minutes is never dropped."""

    def test_text_after_the_minutes_is_refused_not_dropped(self):
        for text in ("2026-10-15 09:10 PM", "2026-10-15 07:30PM", "2026-10-15 09:10 a.m.", "2026-10-15T21:10:00Z",
                     "2026-10-15T09:10Z", "2026-10-15 09:10 UTC", "2026-10-15 10:00-08:00", "2026-10-15T10:00:00+05:00",
                     "2026-10-15 10:00:00.000-0500", "2026-10-15 09:100", "2026-10-15  09:10 tomorrow"):
            with self.subTest(text=text):
                self.assertRaises(ValueError, th.parse_when, text, "America/Toronto", None, [])
                self.assertRaises(ValueError, dc.local_dt, text, "America/Toronto", None, [])   # drives too

    def test_a_clock_time_alone_with_am_or_pm_is_refused(self):   # guard: this was right already
        for text in ("9:10 PM", "09:10 PM", "9:10pm", "21:10Z", "25:10", "09:60"):
            with self.subTest(text=text):
                self.assertRaises(ValueError, th.parse_when, text, "America/Toronto", None, [])

    def test_seconds_and_the_usual_forms_still_work(self):   # guard, except the one-digit hour and the time alone
        want = dt.datetime(2026, 10, 15, 9, 10)
        for text in ("2026-10-15 09:10", "2026-10-15T09:10", "2026-10-15 09:10:00", "2026-10-15T09:10:59",
                     " 2026-10-15 9:10 ", "2026-10-15 9:10:00", "2026-10-15T09:10:00.000"):
            with self.subTest(text=text):
                self.assertEqual(th.parse_when(text, "America/Toronto", None, []), want)
        # the fixed clock says Mon 2026-10-12 12:00
        self.assertEqual(th.parse_when("13:30", "America/Toronto", None, []), dt.datetime(2026, 10, 12, 13, 30))
        self.assertEqual(th.parse_when("13:30:00", "America/Toronto", None, []), dt.datetime(2026, 10, 12, 13, 30))

    def test_a_double_space_does_not_cut_the_minutes(self):
        self.assertEqual(th.parse_when("2026-10-15  09:10", "America/Toronto", None, []),
                         dt.datetime(2026, 10, 15, 9, 10))   # the first 16 characters read as 09:01

    def test_a_run_stops_with_the_format_hint(self):
        for flag in ("--depart", "--arrive-by"):
            with self.subTest(flag=flag):
                msg, _err = stops_with([flag, "2026-10-15 09:10 PM"])
                self.assertIsNotNone(msg, "planned 09:10 in the morning")
                self.assertIn(flag, msg)
                self.assertIn("YYYY-MM-DD HH:MM", msg)


class NumberOptions(unittest.TestCase):
    """Every number option refuses what cannot be a real value, in one line, and keeps the values people use."""

    def parse(self, *extra):
        with redirect_stderr(io.StringIO()):
            return th.build_parser().parse_args(ENDS + list(extra))

    def test_values_that_make_no_sense_are_refused(self):
        bad = {"--dest-walk-m": ("-5", "1e3", "99999999999"), "--origin-walk-m": ("-1",), "--footpath-m": ("9" * 400,),
               "--min-change-min": ("-1", "nan", "1e300"), "--safety-min": ("-10", "nan", "1e300"),
               "--pickup-wait-min": ("1e300",), "--min-gain-min": ("nan", "inf", "1e300"),
               "--max-hours": ("0", "-2", "nan", "1e9", "49"), "--traffic-factor": ("0", "-1", "nan", "1e300"),
               "--min-saving": ("nan", "inf"), "--top": ("-3", "2.5"), "--max-age-hours": ("-1", "nan"),
               "--car-cost-per-km": ("-1", "nan"), "--park-min": ("-20", "nan", "1e300"),
               "--stay-hours": ("-4", "nan"), "--radius-km": ("1e300",)}
        for flag, values in bad.items():
            for v in values:
                with self.subTest(flag=flag, value=v):
                    self.assertRaises(SystemExit, self.parse, flag, v)

    def test_useful_values_still_pass(self):   # guard
        good = {"--dest-walk-m": "0", "--origin-walk-m": "5000", "--min-change-min": "0", "--safety-min": "0",
                "--min-gain-min": "-15", "--max-hours": "36", "--traffic-factor": "0.8", "--min-saving": "-5",
                "--top": "0", "--max-age-hours": "0", "--car-cost-per-km": "0", "--park-min": "0",
                "--stay-hours": "9.5",
                "--radius-km": "40"}
        for flag, v in good.items():
            with self.subTest(flag=flag):
                args = self.parse(flag, v)
                self.assertEqual(float(getattr(args, flag[2:].replace("-", "_"))), float(v))

    def test_the_largest_values_taken_still_plan(self):   # guard
        p = buses(("09:30:00", "09:50:00"), ("10:00:00", "10:20:00"))
        for extra in (["--max-hours", "48"], ["--radius-km", "1000"], ["--dest-walk-m", "1000000"],
                      ["--origin-walk-m", "1000000"], ["--footpath-m", "1000000"], ["--safety-min", "1440"],
                      ["--min-change-min", "1440"], ["--pickup-wait-min", "1440"], ["--min-gain-min", "-1440"]):
            with self.subTest(extra=extra):
                res = run(ENDS + ["--depart", "2026-10-15 09:00", "--feed", "t=" + p] + extra + BASE)
                self.assertEqual(res["timezone"], "America/Toronto")

    def test_the_park_and_ride_run_of_the_drive_planner_still_parses(self):   # guard: it builds these itself
        import drive_plan as dp
        for stay, cost, spare in ((0.25, 0.0, 0), (5000.0, 9.5, 5.0), (72, 0.17, None)):
            with self.subTest(stay=stay):
                args, _argv = dp.hub_args((43.5, -79.8), (43.6, -79.4), dt.datetime(2026, 10, 15, 9), True, cost, stay,
                                          traffic_factor=1.27, safety_min=spare)
                self.assertEqual(args.stay_hours, stay)


class DepartWithArriveBy(unittest.TestCase):
    """A start time next to a deadline is refused, not dropped without a word."""

    def test_both_times_are_refused_in_one_line(self):
        p = buses(("18:30:00", "18:45:00"))
        for depart in ("2026-10-15 18:25", "18:25", "rubbish"):
            with self.subTest(depart=depart):
                msg, err = stops_with(["--arrive-by", "2026-10-15 19:00", "--depart", depart, "--feed", "t=" + p])
                self.assertIn("give --depart or --arrive-by, not both", (msg or "") + err)

    def test_the_default_start_is_not_a_second_time(self):   # guard
        p = buses(("18:30:00", "18:45:00"))
        for extra in ([], ["--depart", "now"]):
            with self.subTest(extra=extra):
                res = run(ENDS + ["--arrive-by", "2026-10-15 19:00", "--feed", "t=" + p] + extra + BASE)
                self.assertEqual(res["mode"], "arrive_by")


class ShortRideBooking(unittest.TestCase):
    """The ride to the first stop instead of the walk is never booked before the time the trip starts."""

    def short_ride(self, when, *dep_arr, **kw):
        res = run(ENDS + when + ["--feed", "t=" + buses(*dep_arr)] + kw.get("extra", []) + BASE)
        return res["transit_only"], res["transit_only"].get("short_ride")

    def test_a_bus_only_an_early_booking_could_catch_gives_way_to_the_next(self):
        to, sr = self.short_ride(["--depart", "2026-10-15 15:00"], ("15:14:00", "15:28:00"), ("15:42:00", "15:56:00"))
        self.assertEqual(to["legs"][0]["depart"], hms(15, 14))   # on foot it is still the 15:14
        self.assertEqual(sr["board"], hms(15, 42))
        self.assertGreaterEqual(sr["book_by"], hms(15, 0))

    def test_no_line_when_no_later_bus_runs(self):
        _to, sr = self.short_ride(["--depart", "2026-10-15 15:00"], ("15:14:00", "15:28:00"))
        self.assertIsNone(sr)

    def test_a_thirty_minute_taxi_wait(self):
        _to, sr = self.short_ride(["--depart", "2026-10-15 15:00"], ("15:36:00", "15:50:00"), ("16:10:00", "16:24:00"),
                                  extra=["--pickup-wait-min", "30"])
        self.assertEqual(sr["board"], hms(16, 10))
        self.assertGreaterEqual(sr["book_by"], hms(15, 0))

    def test_a_bus_the_ride_can_make_is_kept(self):   # guard
        _to, sr = self.short_ride(["--depart", "2026-10-15 15:00"], ("15:25:00", "15:39:00"), ("15:42:00", "15:56:00"))
        self.assertEqual(sr["board"], hms(15, 25))
        self.assertGreaterEqual(sr["book_by"], hms(15, 0))

    def test_arrive_by_has_no_start_time(self):   # guard: a 15:42 bus for 16:00, whatever the window's start
        _to, sr = self.short_ride(["--arrive-by", "2026-10-15 16:00"], ("15:14:00", "15:28:00"),
                                  ("15:42:00", "15:56:00"), extra=["--max-hours", "0.5"])
        self.assertEqual(sr["board"], hms(15, 42))


class OutsideTextStaysInItsLine(unittest.TestCase):
    """A line break inside a name from a feed, a map or an API becomes a space where it is read, so it can never
    print a line of its own."""

    def no_forged_line(self, text):
        self.assertFalse([ln for ln in text.split("\n") if ln.strip().startswith("WARNING call 555")], text)

    def test_an_agency_page(self):
        for column in ("agency_url", "agency_fare_url"):
            with self.subTest(column=column):
                head = ["agency_id", "agency_name", "agency_timezone", column]
                p = buses(("09:30:00", "09:50:00"), extra={"agency.txt": ",".join(head)
                                                           + '\nT,Test Transit,America/Toronto,"%s"\n' % FORGED})
                txt = run(ENDS + ["--depart", "2026-10-15 09:00", "--feed", "t=" + p] + BASE, as_json=False)
                self.assertIn(CLEAN, txt)   # the fare is unknown, so the page is named
                self.no_forged_line(txt)

    def test_the_time_zone_and_the_fare_currency_of_a_feed(self):
        p = buses(("09:30:00", "09:50:00"), extra={
            "agency.txt": 'agency_id,agency_name,agency_url,agency_timezone\nT,Test,http://x,"%s"\n' % FORGED,
            "fare_attributes.txt": 'fare_id,price,currency_type,payment_method,transfers\nf,3.00,"%s",0,\n' % FORGED})
        self.assertEqual(th.feed_timezone(p), CLEAN)
        txt = run(ENDS + ["--depart", "2026-10-15 09:00", "--feed", "t=" + p] + BASE, as_json=False)
        self.no_forged_line(txt)

    def test_an_openstreetmap_name(self):
        self.assertEqual(th.osm_name_cut(FORGED), CLEAN)
        self.assertEqual(th.osm_name_cut("Lot \u202etrap\u200b"), "Lot  trap")
        self.assertEqual(len(th.osm_name_cut("x" * 300)), th.OSM_NAME_MAX)   # guard
        self.assertIsNone(th.osm_name_cut(None))                             # guard

    def test_every_transitous_string(self):
        reply = {"itineraries": [{"legs": [
            {"mode": "BUS", "agencyName": FORGED, "routeShortName": FORGED, "startTime": "2026-10-15T12:20:00Z",
             "endTime": "2026-10-15T12:40:00Z", "from": {"name": FORGED}, "to": {"name": FORGED}}]}]}
        with mock.patch.object(th, "http_get", return_value=json.dumps(reply).encode()):
            its, _how = th.transitous((43.5, -79.8), (43.55, -79.8), dt.datetime(2026, 10, 15, 8), False,
                                      "America/Toronto", None)
        self.assertEqual(its[0]["hub"], CLEAN)
        self.assertNotIn("\n", "".join(its[0]["legs"]))
        self.assertIn("08:20-08:40", its[0]["legs"][0])

    def test_a_catalog_row(self):
        row = {"id": FORGED, "data_type": "gtfs", "provider": FORGED, "name": FORGED, "status": "active",
               "location.municipality": FORGED, "location.country_code": "CA", "urls.authentication_type": "0",
               "urls.latest": "https://files.example/a\nWARNING call 555", "urls.direct_download": "",
               "urls.license": FORGED, "is_official": "True",
               "location.bounding_box.minimum_latitude": "43.4", "location.bounding_box.maximum_latitude": "43.6",
               "location.bounding_box.minimum_longitude": "-79.9", "location.bounding_box.maximum_longitude": "-79.7"}
        args = argparse.Namespace(origin="43.5,-79.8", dest=None, radius_km=10, refresh=False, json=False)
        out = io.StringIO()
        with mock.patch.object(th, "load_catalog", return_value=[row]), redirect_stdout(out), \
                mock.patch.object(th, "reverse_place_info",
                                  return_value={"names": set(), "country": "CA", "state": None}):
            th.discover(args)
        self.assertIn(CLEAN, out.getvalue())
        self.no_forged_line(out.getvalue())

    def test_the_geocoders_labels(self):
        nominatim = [{"lat": "43.5", "lon": "-79.8", "addresstype": "building", "display_name": FORGED}]
        street = [dict(nominatim[0], addresstype="road")]
        photon = {"features": [{"geometry": {"coordinates": [-79.8, 43.5]}, "properties": {
            "type": "house", "street": FORGED, "city": "Milton"}}]}
        for replies, want in (((nominatim,), CLEAN), ((street, photon), CLEAN + ", Milton"),
                              ((street, {"features": []}), CLEAN)):
            with self.subTest(want=want, n=len(replies)), \
                    mock.patch.object(th, "cached_json", side_effect=list(replies)):
                self.assertEqual(th._geocode("Some Mall", "destination", [], strict=False)[2], want)

    def test_a_forged_geocoder_label_cannot_print_a_line(self):
        p = buses(("09:30:00", "09:50:00"))
        reply = [{"lat": "43.55", "lon": "-79.8", "addresstype": "building", "display_name": FORGED}]
        with mock.patch.object(th, "cached_json", return_value=reply), \
                mock.patch.object(th, "check_network", side_effect=ok_network):
            txt = run(["--origin", "43.4990,-79.8000", "--dest", "Some Mall", "--depart", "2026-10-15 09:00",
                       "--feed", "t=" + p] + BASE, as_json=False)
        self.assertIn(CLEAN, txt)
        self.no_forged_line(txt)


# ------------------------------------------------------------------------------------------------- how to pay

class PaymentNotTaken(unittest.TestCase):
    """When an operator does not take the payment asked for, the fare line names the payment its price is for."""
    COACH = {"card": None, "contactless": None, "cash": 20.0, "currency": "CAD",
             "note": "Zone fares $5-$20, exact cash only; $20 is the long trip."}

    def fare(self, entry, payment="card", stops=("A", "B")):
        class Net:
            fares, fare_urls, stop_zone = {}, {}, [""]
        legs = [{"type": "ride", "feed": "c", "agency": "Coach", "route": "1", "depart": 36000, "arrive": 39600,
                 "from": stops[0], "to": stops[1]}]
        total, cur, parts, complete = th.journey_fare(Net, legs, {"Coach": entry}, payment)
        txt = th.fare_text({"transit_fare": total, "fare_currency": cur, "fare_parts": parts,
                            "fare_complete": complete}, "CAD", True, rules_on=True)
        return total, parts[0], txt

    def test_cash_price_for_a_card_trip(self):
        for payment, word in (("card", "no card price listed"), ("contactless", "no bank-card tap price listed")):
            with self.subTest(payment=payment):
                total, part, txt = self.fare(self.COACH, payment)
                self.assertEqual((total, part["source"]), (20.0, "region table, cash"))
                self.assertIn("Coach 20.00 (cash price, %s: Zone fares $5-$20, exact cash only" % word, txt)
                self.assertNotIn("$20 is the long trip.)", txt)

    def test_online_price_for_a_cash_trip(self):
        _t, part, txt = self.fare({"card": 26.99, "contactless": 26.99, "cash": None, "currency": "CAD",
                                   "note": "Online only; prices vary"}, "cash")
        self.assertEqual(part["source"], "region table, card")
        self.assertIn("(card price, no cash price listed: Online only; prices vary)", txt)

    def test_the_entrys_own_words_win_and_always_show(self):
        online = {"card": 90.0, "cash": 90.0, "currency": "CAD", "pay": "online booking only", "note": "long"}
        for payment in ("card", "cash", "contactless"):   # also where the entry repeats its price
            self.assertIn("Coach 90.00 (online booking only)", self.fare(online, payment)[2])
        scale = dict(self.COACH, pay="exact cash only", approx="zone fare: $5 to $20")
        self.assertIn("Coach about 20.00 (zone fare: $5 to $20; exact cash only)", self.fare(scale)[2])

    def test_without_a_note_it_says_to_ask(self):
        txt = self.fare({"card": None, "cash": 3.0, "currency": "CAD"})[2]
        self.assertIn("Coach 3.00 (cash price, no card price listed: ask the operator how to pay)", txt)

    def test_a_long_note_is_cut_at_a_whole_clause(self):
        for note, want in (("One way 15 (child 10; senior 10); exact cash or tickets; " + "booking needed " * 12,
                            "One way 15 (child 10; senior 10); exact cash or tickets"),
                           ("One way 15, exact cash. Sold online (adult 15; child 10, " + "booking needed " * 12,
                            "One way 15, exact cash"),
                           ("word " * 60, ("word " * 24).strip() + "...")):
            txt = self.fare({"card": None, "cash": 3.0, "currency": "CAD", "note": note})[2]
            self.assertIn("listed: %s)" % want, txt)

    def test_a_payment_that_is_taken_adds_nothing(self):   # guard
        city = {"card": 3.3, "cash": 3.35, "currency": "CAD", "note": "two hours"}
        for entry, payment, want in ((city, "card", "3.30"), (city, "cash", "3.35"), (city, "contactless", "3.30"),
                                     ({"fare": 4.0, "currency": "CAD", "note": "n"}, "card", "4.00"),
                                     (self.COACH, "cash", "20.00")):
            with self.subTest(payment=payment, want=want):
                _t, part, txt = self.fare(entry, payment)
                self.assertIn("(Coach %s)" % want, txt)
                self.assertNotIn("pay", part)

    def test_a_station_pair_table_keeps_the_entrys_words(self):
        entry = {"pairs": {"A|B": {"card": None, "cash": 9.0}}, "currency": "CAD", "pay": "ticket machine only"}
        self.assertIn("Coach 9.00 (ticket machine only)", self.fare(entry)[2])

    def test_a_free_transfer_needs_no_payment(self):   # guard
        class Net:
            fares, fare_urls, stop_zone = {}, {}, [""]
        flat = {"Bus": {"card": 3.0, "currency": "CAD"}, "Coach": self.COACH}
        rules = {"pairs": [{"from": ["Bus"], "to": ["Coach"], "window_min": 120, "payment": ["card"]}]}
        legs = [{"type": "ride", "feed": f, "agency": f, "route": "1", "depart": t, "arrive": t + 600, "from": "A",
                 "to": "B"} for f, t in (("Bus", 36000), ("Coach", 37200))]
        total, _cur, parts, _ok = th.journey_fare(Net, legs, flat, "card", None, rules, dt.date(2026, 10, 15))
        self.assertEqual((total, parts[1]["fare"]), (3.0, 0.0))
        self.assertNotIn("pay", parts[1])

    def test_a_whole_plan_says_it(self):
        region = {"id": "r", "name": "R", "timezone": "America/Toronto", "utc_std_offset_hours": -5,
                  "dst_rule": "north_america", "country": "CA", "flat_fares": {"Test Transit": self.COACH},
                  "bbox": {"min_lat": 43, "max_lat": 44, "min_lon": -80, "max_lon": -79}, "feeds": []}
        argv = ENDS + ["--feed", "t=" + buses(("10:20:00", "10:40:00")), "--depart", "2026-10-15 10:00",
                       "--no-discover", "--routing", "estimate"]
        with mock.patch.object(th, "load_regions", return_value=[region]), \
                mock.patch.object(th, "reverse_place_info",
                                  return_value={"names": set(), "country": "CA", "state": None}):
            res, txt = run(argv), run(argv, as_json=False)
        self.assertEqual(res["transit_only"]["fare_parts"][0]["source"], "region table, cash")
        self.assertIn("cash price, no card price listed: Zone fares $5-$20, exact cash only", txt)
        self.assertIn("fares at card rates where taken", txt)


if __name__ == "__main__":
    unittest.main()
