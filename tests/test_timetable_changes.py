"""Tests for what happens when timetables and clocks change: zones that stopped changing their clocks, files that
start after the trip, a previous copy kept beside the new one, services without trips, runs that left a day or more
earlier, failed addresses named in warnings.

Offline: synthetic feeds (local files, or downloads answered by a stub), a fixed clock.
Run: PYTHONPATH=tools/ci TRIP_PLANNER_NO_NETWORK=1 python -m unittest tests.test_timetable_changes -v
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
import shutil
import sys
import tempfile
import time
import types
import unittest
import urllib.error
from contextlib import redirect_stderr
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_engine import hms, pin_clock, th  # noqa: E402  (test_engine adds the scripts folder)
from test_review_gtfs import BASE, feed, run  # noqa: E402

_CLOCK = pin_clock()   # Mon 2026-10-12 12:00 in Toronto
URL, MIRROR = "https://agency.example/gtfs.zip", "https://mirror.example/gtfs.zip"
ENDS = ["--origin", "43.4990,-79.8000", "--dest", "43.5500,-79.8000"]
MON, SUN = dt.date(2026, 10, 12), dt.date(2026, 10, 18)   # a period ends on Saturday the 17th, the next starts on SUN


def setUpModule():
    _CLOCK.start()


def tearDownModule():
    _CLOCK.stop()


def hours(td):
    return td.total_seconds() / 3600.0


def daily(first, last, *trips, **kw):
    """A feed that runs every day from first to last (YYYYMMDD); trips: (id, departure at A, arrival at C)."""
    rows = []
    for tid, dep, arr in trips or [("t1", "10:00:00", "10:30:00")]:
        rows += [(tid, dep, dep, "A", 1, 0, 0), (tid, arr, arr, "C", 2, 0, 0)]
    return feed([("1", "ALL", t[0], "C") for t in trips or [("t1",)]], rows,
                calendar=[("ALL", 1, 1, 1, 1, 1, 1, 1, first, last)], **kw)


def body(path):
    with open(path, "rb") as fh:
        return fh.read()


class Reply(io.BytesIO):
    headers = {}


class Web:
    """Answers downloads from `pages` (url -> file, or an exception) and counts them."""

    def __init__(self, pages):
        self.pages, self.asked, self.errors = pages, [], []

    def close(self):
        for e in self.errors:
            e.close()

    def __call__(self, req, *a, **k):
        url = req.full_url
        self.asked.append(url)
        page = self.pages.get(url)
        if page is None:
            page = urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
            self.errors.append(page)
        if isinstance(page, Exception):
            raise page
        return Reply(body(page))


class Downloads(unittest.TestCase):
    """A cache folder of its own and a stubbed web for each test."""

    def setUp(self):
        self.cache = tempfile.mkdtemp(dir=_TMP)
        self.web = Web({})
        self.addCleanup(self.web.close)
        for p in (mock.patch.dict(os.environ, {"TRIP_PLANNER_CACHE": self.cache}),
                  mock.patch.object(th.urllib.request, "urlopen", self.web)):
            p.start()
            self.addCleanup(p.stop)

    def cached(self, url=URL, age_h=0.0):
        """The cache file of url, made age_h hours old."""
        path = th._feed_cache_path("t", url)
        os.utime(path, (time.time() - age_h * 3600,) * 2)
        return path

    def age(self, hours_old):
        """Make the cached file of URL that old; the day it then says it was downloaded."""
        return dt.date.fromtimestamp(os.path.getmtime(self.cached(age_h=hours_old))).isoformat()

    def empty_cache(self):
        for name in os.listdir(self.cache):
            os.remove(os.path.join(self.cache, name))

    def prev(self, url=URL):
        return th._feed_cache_path("t", url)[:-4] + ".prev.zip"

    def download(self, page, url=URL):
        self.web.pages[url] = page
        return th.fetch_url("t", url, 72, True, [])

    def choose(self, day, urls=(URL,), refresh=False, near=(), **kw):
        args = types.SimpleNamespace(max_age_hours=72, refresh=refresh)
        w = []
        return th.choose_feed_file("t", "Test Transit", list(urls), day, list(near), args, w, **kw), w

    def plan(self, when, urls=(URL,), extra=()):
        """A whole run on the feed at urls[0] (a region file with one feed and all the addresses)."""
        region = {"id": "r", "name": "R", "timezone": "America/Toronto", "utc_std_offset_hours": -5,
                  "dst_rule": "north_america", "country": "CA",
                  "bbox": {"min_lat": 43, "max_lat": 44, "min_lon": -80, "max_lon": -79},
                  "feeds": [dict({"id": "t", "name": "Test Transit", "urls": list(urls)}, **dict(extra))]}
        with mock.patch.object(th, "load_regions", return_value=[region]), \
                mock.patch.object(th, "reverse_place_info",
                                  return_value={"names": set(), "country": "CA", "state": None}):
            return run(ENDS + when + ["--no-discover", "--routing", "estimate"])


# ------------------------------------------------------------------------------------------------ clocks

class WesternClocks(unittest.TestCase):
    """British Columbia, Alberta, the Northwest Territories and Manitoba do not put the clock back on 2026-11-01."""
    FIXED = {"America/Vancouver": -7, "Canada/Pacific": -7, "America/Edmonton": -6, "Canada/Mountain": -6,
             "America/Yellowknife": -6, "America/Winnipeg": -5, "Canada/Central": -5}

    def setUp(self):
        p = mock.patch.object(th, "_zoneinfo", return_value=None)   # Windows without tzdata, or Python 3.8
        p.start()
        self.addCleanup(p.stop)

    def test_no_change_from_november_2026_on(self):
        for zone, off in self.FIXED.items():
            for local in (dt.datetime(2026, 11, 1, 3), dt.datetime(2026, 12, 15, 12), dt.datetime(2027, 1, 4, 8),
                          dt.datetime(2027, 3, 14, 12), dt.datetime(2027, 7, 1, 12), dt.datetime(2028, 1, 10, 8)):
                with self.subTest(zone=zone, local=local):
                    self.assertEqual(hours(th.offset_at_local(local, zone, None)[0]), off)
                    self.assertEqual(hours(th.offset_at_utc(local - dt.timedelta(hours=off), zone, None)[0]), off)

    def test_the_old_rule_still_holds_before(self):   # guard
        for zone, off in self.FIXED.items():
            for local, want in ((dt.datetime(2025, 12, 15, 12), off - 1), (dt.datetime(2026, 1, 15, 12), off - 1),
                                (dt.datetime(2026, 3, 8, 1), off - 1), (dt.datetime(2026, 3, 8, 4), off),
                                (dt.datetime(2026, 10, 15, 12), off), (dt.datetime(2025, 7, 1, 12), off)):
                with self.subTest(zone=zone, local=local):
                    self.assertEqual(hours(th.offset_at_local(local, zone, None)[0]), want)

    def test_their_neighbours_still_change(self):   # guard
        for zone, off in (("America/Los_Angeles", -8), ("America/Denver", -7), ("America/Chicago", -6),
                          ("America/Toronto", -5), ("Canada/Eastern", -5)):
            with self.subTest(zone=zone):
                self.assertEqual(hours(th.offset_at_local(dt.datetime(2026, 12, 15, 12), zone, None)[0]), off)
                self.assertEqual(hours(th.offset_at_local(dt.datetime(2027, 7, 1, 12), zone, None)[0]), off + 1)

    def test_a_coach_file_in_utc_lands_on_the_local_clock(self):
        p = feed([("1", "WK", "t1", "C")], [("t1", "18:00:00", "18:00:00", "A", 1, 0, 0),
                                            ("t1", "18:30:00", "18:30:00", "C", 2, 0, 0)],
                 calendar=[("WK", 1, 1, 1, 1, 1, 1, 1, "20260101", "20271231")],
                 extra={"agency.txt": "agency_id,agency_name,agency_url,agency_timezone\nT,Coach,http://x,UTC\n"})
        net = th.Network()
        th.load_feed(net, "t", "test", p, dt.date(2026, 12, 15), 0, 86399, local_tz="America/Vancouver")
        self.assertEqual([c[0] for c in net.conns], [hms(11, 0)])


class OldZoneDatabase(unittest.TestCase):
    """A time zone database from before the change is not believed for these clocks; a current one is."""

    def offsets(self, winter_2026):
        class Zone(dt.tzinfo):
            def utcoffset(self, when):
                return dt.timedelta(hours=winter_2026)

            def fromutc(self, when):
                return when + self.utcoffset(when)
        with mock.patch.dict(sys.modules, {"zoneinfo": types.SimpleNamespace(ZoneInfo=lambda name: Zone())}), \
                mock.patch.object(th, "_ZONES", {}):
            return th.offset_at_local(dt.datetime(2027, 1, 4, 8), "America/Vancouver", None)

    def test_an_old_database_gives_way_to_the_built_in_rule(self):
        off, how = self.offsets(-8)
        self.assertEqual((hours(off), how), (-7, "built-in rule"))

    def test_a_current_database_is_used(self):   # guard
        off, how = self.offsets(-7)
        self.assertEqual((hours(off), how), (-7, "zoneinfo"))


class SameClockOnTheDay(unittest.TestCase):
    """Two zones are compared on the trip's own dates: from 2026 Winnipeg keeps Toronto's clock in winter only."""

    def test_by_date(self):
        w, t = "America/Winnipeg", "America/Toronto"
        for zoneinfo in (True, False):
            with mock.patch.object(th, "_zoneinfo", th._zoneinfo if zoneinfo else (lambda name: None)):
                with self.subTest(zoneinfo=zoneinfo):
                    self.assertTrue(th.same_clock(w, t, dt.date(2026, 12, 15)))
                    self.assertFalse(th.same_clock(w, t, dt.date(2026, 10, 15)))
                    self.assertFalse(th.same_clock(w, t, dt.date(2027, 7, 1)))
                    self.assertFalse(th.same_clock(w, t, dt.date(2026, 10, 31), dt.date(2026, 11, 1)))
                    self.assertTrue(th.same_clock("America/New_York", t, dt.date(2027, 7, 1)))
                    self.assertFalse(th.same_clock("America/Vancouver", "America/Los_Angeles", dt.date(2026, 12, 15)))

    def test_two_feeds_of_one_trip(self):   # guard
        # in winter Winnipeg and Toronto show the same time: no warning about two clocks (in October the Winnipeg
        # file is moved to Toronto time, so there is none either)
        ps = [daily("20260901", "20261231", extra={"agency.txt": "agency_id,agency_name,agency_url,agency_timezone\n"
                                                                 "T,T,http://x,%s\n" % z})
              for z in ("America/Toronto", "America/Winnipeg")]
        for day in ("2026-10-15", "2026-12-15"):
            res = run(ENDS + ["--feed", "a=" + ps[0], "--feed", "b=" + ps[1], "--depart", day + " 09:45"] + BASE)
            self.assertFalse([w for w in res["warnings"] if "different time zones" in w], res["warnings"])
            self.assertEqual(len(res["feeds"]), 2)

    def test_an_unknown_zone_never_matches(self):   # the computer's own clock says nothing about a zone
        with mock.patch.object(th, "_zoneinfo", return_value=None):
            self.assertFalse(th.same_clock("America/Nowhere", "America/Elsewhere", dt.date(2026, 12, 15)))

    def trips(self, day, agency_tz, local_tz):
        p = feed([("1", "WK", "t1", "C")], [("t1", "10:00:00", "10:00:00", "A", 1, 0, 0),
                                            ("t1", "10:30:00", "10:30:00", "C", 2, 0, 0)],
                 calendar=[("WK", 1, 1, 1, 1, 1, 1, 1, "20260101", "20271231")],
                 extra={"agency.txt": "agency_id,agency_name,agency_url,agency_timezone\n"
                                      "T,T,http://x,%s\n" % agency_tz})
        net = th.Network()
        th.load_feed(net, "t", "test", p, day, 0, 86399, local_tz=local_tz)
        return [c[0] for c in net.conns]

    def test_an_eastern_file_on_a_manitoba_trip(self):
        for zoneinfo in (True, False):
            with mock.patch.object(th, "_zoneinfo", th._zoneinfo if zoneinfo else (lambda name: None)):
                with self.subTest(zoneinfo=zoneinfo):
                    args = ("America/Toronto", "America/Winnipeg")
                    self.assertEqual(self.trips(dt.date(2027, 7, 1), *args), [hms(9, 0)])
                    self.assertEqual(self.trips(dt.date(2027, 1, 14), *args), [hms(10, 0)])


# ------------------------------------------------------------------------------------------- the copy kept

OLD = ("20260901", "20261017")    # the period that runs now
NEW = ("20261018", "20261231")    # the next one, published early


class PreviousCopy(Downloads):
    """A download that replaces a timetable still in force keeps the old file beside it."""

    def test_the_old_file_stays_beside_the_new_one(self):
        old, new = daily(*OLD), daily(*NEW)
        self.download(old)
        made = self.cached(age_h=50)
        when = os.path.getmtime(made)
        self.assertEqual(self.download(new), made)
        self.assertEqual(body(made), body(new))
        self.assertEqual(body(self.prev()), body(old))
        self.assertAlmostEqual(os.path.getmtime(self.prev()), when, delta=2)   # still says when it was downloaded
        self.assertEqual(len(os.listdir(self.cache)), 2)

    def test_the_same_timetable_again_does_not_push_it_out(self):
        old, new = daily(*OLD), daily(*NEW)
        again = daily(*NEW, extra={"feed_info.txt": "feed_version\n2\n"})   # other bytes, the same dates
        for page in (old, new, new, again, new):
            self.download(page)
        self.assertEqual(body(self.prev()), body(old))

    def test_nothing_is_kept_when_the_new_file_covers_the_old_days(self):   # guard: the usual weekly update
        self.download(daily(*OLD))
        self.download(daily("20260901", "20261231"))
        self.assertFalse(os.path.exists(self.prev()))
        self.download(daily("20261005", "20270131"))   # an earlier start that is over already
        self.assertFalse(os.path.exists(self.prev()))

    def test_last_nights_service_still_counts(self):
        # today is the 12th: the old file ran until the 11th, and its last runs end this morning
        self.download(daily("20260901", "20261011"))
        self.download(daily("20261012", "20261231"))
        self.assertTrue(os.path.exists(self.prev()))

    def test_one_copy_the_one_that_fills_the_nearest_day(self):
        now, later, last = daily("20260901", "20261014"), daily("20261015", "20261031"), daily("20261101", "20261231")
        for page in (now, later, last):
            self.download(page)
        self.assertEqual(body(self.prev()), body(now))   # tomorrow matters before the 20th
        self.assertEqual(len(os.listdir(self.cache)), 2)

    def test_a_copy_that_fills_an_earlier_day_replaces_one_that_does_not(self):
        now = daily(*OLD)
        for page in (daily("20261018", "20261031"), now, daily("20261101", "20261231")):
            self.download(page)
        self.assertEqual(body(self.prev()), body(now))

    def test_of_two_that_fill_the_same_day_the_newer_one_stays(self):
        corrected = daily("20261012", "20261031")
        for page in (daily(*OLD), daily(*NEW), corrected):
            self.download(page)   # on the 12th the first file is kept: the corrected one lacks last night
        with mock.patch.object(th, "utc_now", return_value=dt.datetime(2026, 10, 14, 16)):
            self.download(daily(*NEW))
        self.assertEqual(body(self.prev()), body(corrected))

    def test_a_newer_copy_of_the_same_days_replaces_an_older_one(self):
        first, fixed = daily(*OLD), daily(*OLD, extra={"feed_info.txt": "feed_version\n2\n"})
        for page in (first, daily(*NEW), fixed, daily(*NEW)):
            self.download(page)
        self.assertEqual(body(self.prev()), body(fixed))

    def test_deleted_once_its_last_day_is_over(self):
        self.download(daily(*OLD))
        self.download(daily(*NEW))
        with mock.patch.object(th, "utc_now", return_value=dt.datetime(2026, 10, 18, 16)):
            self.choose(SUN)
            self.assertTrue(os.path.exists(self.prev()))   # the night of the 17th runs into the 18th
        with mock.patch.object(th, "utc_now", return_value=dt.datetime(2026, 10, 19, 16)):
            self.choose(dt.date(2026, 10, 19))
        self.assertFalse(os.path.exists(self.prev()))

    def test_an_interrupted_or_broken_download_changes_nothing(self):   # guard for the files, new for the copy
        old = daily(*OLD)
        self.download(old)
        for page in (OSError("connection lost"), urllib.error.HTTPError(URL, 503, "busy", {}, io.BytesIO(b""))):
            self.web.pages[URL] = page
            self.assertEqual(th.fetch_url("t", URL, 72, True, []), self.cached())
        self.assertEqual(body(self.cached()), body(old))
        self.assertEqual(len(os.listdir(self.cache)), 1)

    def test_an_unreadable_old_file_does_not_stop_the_download(self):   # guard
        with open(self.touch(), "wb") as fh:
            fh.write(b"not a zip")
        new = daily(*NEW)
        self.assertEqual(body(self.download(new)), body(new))

    def touch(self):
        path = th._feed_cache_path("t", URL)
        open(path, "wb").close()
        return path

    def test_another_run_that_got_there_first(self):
        # between the look at the old file and its copy, another run puts the new file in place
        old, new = daily(*OLD), daily(*NEW)
        self.download(old)
        self.download(new)           # the real earlier copy
        mid = daily("20261018", "20261130")
        self.download(mid)           # now in the cache, and `new` replaces it again
        real = shutil.copy2

        def copy2(a, b, **k):
            shutil.copyfile(new, a)
            return real(a, b, **k)
        with mock.patch.object(shutil, "copy2", copy2):
            self.download(new)
        self.assertEqual(body(self.prev()), body(old))

    def test_a_file_another_run_is_reading(self):
        # Windows refuses to replace an open file: wait for it, else use this run's own download, never the old file
        old, new = daily(*OLD), daily(*NEW)
        path = self.download(old)
        real = os.replace
        for refusals in (1, 99):
            shutil.copyfile(old, path)
            left = [refusals]

            def replace(a, b):
                if b == path and left[0]:
                    left[0] -= 1
                    raise PermissionError(13, "in use")
                return real(a, b)
            with self.subTest(refusals=refusals), mock.patch.object(th.os, "replace", replace), \
                    mock.patch.object(th.time, "sleep"):
                got = self.download(new)
                self.assertEqual(body(got), body(new))
                self.assertEqual(got == path, refusals == 1)
                self.assertEqual(th.feed_check(got, SUN, [])[0], True)


    def test_a_file_another_run_is_replacing(self):
        # for an instant Windows refuses to open it too
        path, real, left = self.download(daily(*OLD)), th.zipfile.ZipFile, [1]

        def busy(*a, **k):
            if left[0]:
                left[0] -= 1
                raise PermissionError(13, "in use")
            return real(*a, **k)
        with mock.patch.object(th.zipfile, "ZipFile", busy), mock.patch.object(th.time, "sleep"):
            self.assertTrue(th.feed_check(path, MON, [])[0])


class EarlierFileUsed(Downloads):
    """A trip before the new period starts uses the file kept from the period that still runs."""

    def setUp(self):
        super().setUp()
        self.download(daily(*OLD))
        self.old_day = self.age(60)
        self.download(daily(*NEW))

    def test_a_trip_before_the_new_file_starts(self):
        path, w = self.choose(dt.date(2026, 10, 15))
        self.assertEqual(path, self.prev())
        self.assertEqual(len(w), 1, w)
        for part in ("Test Transit", "starts on 2026-10-18", "downloaded " + self.old_day, "2026-10-15", "Confirm"):
            self.assertIn(part, w[0])

    def test_a_whole_plan(self):
        res = self.plan(["--depart", "2026-10-15 09:45"])
        self.assertEqual(res["transit_only"]["arrive"], hms(10, 30))
        self.assertEqual([(f["service_from"], f["service_to"]) for f in res["feeds"]], [("2026-09-01", "2026-10-17")])
        self.assertTrue([w for w in res["warnings"] if "starts on 2026-10-18" in w], res["warnings"])
        self.assertFalse([w for w in res["warnings"] if "NO service" in w], res["warnings"])

    def test_in_the_very_run_that_downloads_the_new_file(self):
        self.empty_cache()
        self.download(daily(*OLD))
        self.cached(age_h=80)   # past the 72 hours a cached file is used for
        self.web.pages[URL] = daily(*NEW)
        path, w = self.choose(dt.date(2026, 10, 15))
        self.assertEqual(path, self.prev())
        self.assertIn("starts on 2026-10-18", w[0])

    def test_a_file_that_is_over_says_where_to_look(self):
        note = {"ended_note": "The buses may still run: see https://example.org/schedules"}
        for day, said in (("2027-06-01", True), ("2026-08-15", False)):   # past its last day; before its first one
            with self.assertRaises(SystemExit) as stop:   # its only timetable has nothing that day
                self.plan(["--depart", day + " 09:45"], extra=note)
            w = [w for w in str(stop.exception).splitlines() if "NO service on " + day in w]
            self.assertEqual(len(w), 1, stop.exception)
            self.assertEqual(w[0].endswith(note["ended_note"]), said, w[0])

    def test_a_trip_in_the_new_period_uses_the_new_file_without_a_word(self):   # guard
        path, w = self.choose(dt.date(2026, 10, 20))
        self.assertEqual((path, w), (self.cached(), []))

    def test_another_listed_address_comes_before_the_copy_kept(self):   # guard
        self.web.pages[MIRROR] = daily(*OLD)
        path, w = self.choose(dt.date(2026, 10, 15), urls=(URL, MIRROR))
        self.assertEqual(path, th._feed_cache_path("t", MIRROR))
        self.assertIn("fallback copy #1", w[0])

    def test_a_day_off_inside_the_new_file_is_not_filled(self):   # the new file knows its own holidays
        self.download(daily("20261014", "20261231", extra={
            "calendar_dates.txt": "service_id,date,exception_type\nALL,20261015,2\n"}))
        self.assertTrue(os.path.exists(self.prev()))
        path, w = self.choose(dt.date(2026, 10, 15))
        self.assertEqual((path, w), (self.cached(), []))

    def test_the_copy_of_a_dead_address(self):
        os.remove(self.cached())
        self.web.pages[URL] = None
        path, w = self.choose(dt.date(2026, 10, 15))
        self.assertEqual(path, self.prev())
        self.assertIn("404", w[0])
        self.assertIn(URL, w[0])

    def test_a_feed_far_from_the_trip_is_still_skipped(self):   # guard
        self.assertEqual(self.choose(dt.date(2026, 10, 15), near=[(50.0, -100.0, 1000)]), (None, []))


class FetchedAgain(Downloads):
    """A cached file that ends before the trip is downloaded again, once, before it is believed."""

    def test_a_file_that_ended_is_renewed(self):
        for age, asked in ((40, 1), (2, 1), (0.5, 0)):
            with self.subTest(age=age):
                self.empty_cache()
                self.download(daily(*OLD))
                self.cached(age_h=age)
                self.web.pages[URL], self.web.asked[:] = daily(*NEW), []
                path, _w = self.choose(dt.date(2026, 10, 20))
                self.assertEqual(len(self.web.asked), asked)
                self.assertEqual(th.feed_check(path, dt.date(2026, 10, 20), [])[0], bool(asked))

    def test_a_whole_plan_asks_once(self):
        self.download(daily(*OLD))
        self.cached(age_h=40)
        self.web.pages[URL], self.web.asked[:] = daily(*NEW), []
        res = self.plan(["--depart", "2026-10-20 09:45"])
        self.assertEqual(res["transit_only"]["arrive"], hms(10, 30))
        self.assertEqual(self.web.asked, [URL])

    def test_a_day_off_inside_its_dates_costs_no_download(self):   # guard: the TTC file is 80 MB
        self.download(feed([("1", "WK", "t1", "C")], [("t1", "10:00:00", "10:00:00", "A", 1, 0, 0),
                                                      ("t1", "10:30:00", "10:30:00", "C", 2, 0, 0)]))   # Mon to Fri
        self.cached(age_h=40)
        self.web.asked[:] = []
        self.choose(dt.date(2026, 10, 17))   # a Saturday
        self.assertEqual(self.web.asked, [])

    def test_a_file_that_starts_later_costs_no_download(self):   # guard: no newer file reaches back
        self.download(daily(*NEW))
        self.cached(age_h=40)
        self.web.asked[:] = []
        self.choose(dt.date(2026, 10, 15))
        self.assertEqual(self.web.asked, [])

    def test_a_feed_far_from_the_trip_costs_no_download(self):   # guard
        self.download(daily(*OLD))
        self.cached(age_h=40)
        self.web.asked[:] = []
        self.choose(dt.date(2026, 10, 20), near=[(50.0, -100.0, 1000)])
        self.assertEqual(self.web.asked, [])

    def test_offline_the_cached_file_is_used_without_trying(self):   # guard
        self.download(daily(*OLD))
        self.cached(age_h=40)
        self.web.asked[:] = []
        blocked = mock.Mock(side_effect=lambda hosts, timeout=6: {h: "blocked: DNS lookup failed (x)" for h in hosts})
        with mock.patch.object(sys.modules["test_review_gtfs"], "ok_network", blocked):
            res = self.plan(["--depart", "2026-10-15 09:45"])
            self.assertEqual(res["transit_only"]["arrive"], hms(10, 30))
            with redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, self.plan, ["--depart", "2026-10-20 09:45"])
        self.assertTrue(blocked.called)
        self.assertEqual(self.web.asked, [])

    def test_a_failed_second_download_keeps_the_file_and_names_the_address(self):
        self.download(daily(*OLD))
        self.cached(age_h=40)
        self.web.pages[URL] = None
        path, w = self.choose(dt.date(2026, 10, 20))
        self.assertEqual(path, self.cached())
        self.assertEqual(len(w), 1, w)
        self.assertIn("404", w[0])
        self.assertIn(URL, w[0])

    def test_a_failed_second_download_is_not_repeated(self):
        self.download(daily(*OLD, ("d1", "23:50:00", "24:20:00")))
        self.cached(age_h=40)
        self.web.pages[URL], self.web.asked[:] = None, []
        res = self.plan(["--depart", "2026-10-17 23:30", "--max-hours", "30"])   # two days past the last one
        self.assertEqual(self.web.asked, [URL])
        self.assertEqual(len([w for w in res["warnings"] if "could not be refreshed" in w]), 1, res["warnings"])

    def test_the_night_before_the_first_day_costs_no_download(self):   # guard: no newer file reaches back
        self.download(daily(*NEW, ("e1", "01:30:00", "02:00:00")))
        self.cached(age_h=40)
        self.web.asked[:] = []
        self.plan(["--depart", "2026-10-18 00:10"])
        self.assertEqual(self.web.asked, [])

    def test_a_local_file_is_read_as_it_is(self):   # guard
        p = daily(*OLD)
        os.utime(p, (time.time() - 40 * 3600,) * 2)
        self.assertEqual(self.choose(dt.date(2026, 10, 20), urls=(p,)), (p, []))
        self.assertEqual(self.web.asked, [])


class FailedAddressNamed(Downloads):
    """When the first address is dead and the next file does not reach the day, the warning names the dead one."""

    def test_the_dead_address_is_in_the_warning_without_its_key(self):
        dead = "https://agency.example/old/gtfs.zip?apikey=SECRET_KEY_123"
        self.web.pages[MIRROR] = daily(*OLD)
        path, w = self.choose(dt.date(2026, 10, 20), urls=(dead, MIRROR))
        self.assertEqual(path, th._feed_cache_path("t", MIRROR))
        self.assertEqual(len(w), 1, w)
        for part in ("Test Transit", "https://agency.example/old/gtfs.zip", "404", "2026-10-20"):
            self.assertIn(part, w[0])
        self.assertNotIn("SECRET_KEY_123", w[0])

    def test_a_whole_plan_says_both(self):
        self.web.pages[MIRROR] = daily(*OLD)
        with self.assertRaises(SystemExit) as ctx, redirect_stderr(io.StringIO()):
            self.plan(["--depart", "2026-10-20 09:45"], urls=(URL, MIRROR))
        self.assertIn(URL + " failed (HTTP Error 404: Not Found)", str(ctx.exception))
        self.assertIn("NO service on 2026-10-20", str(ctx.exception))

    def test_no_failure_no_extra_warning(self):   # guard
        self.web.pages.update({URL: daily(*OLD), MIRROR: daily(*OLD)})
        self.assertEqual(self.choose(dt.date(2026, 10, 20), urls=(URL, MIRROR))[1], [])


class TwoRunsAtOnce(Downloads):
    """Windows refuses to replace a file while another run is reading it."""
    BY_HAND = {"id": "hand", "manual": {
        "agency": "Hand Bus", "services": {"d": {"start": "2026-01-01", "end": "2027-12-31"}},
        "routes": [{"route": "1", "trips": [{"service": "d", "stops": [["A", 43.5, -79.5, "10:00"],
                                                                       ["B", 43.6, -79.5, "10:30"]]}]}]}}

    def test_both_write_the_same_hand_entered_timetable(self):
        move = os.replace

        def other_run_was_first(src, dst):
            move(src, dst)
            raise PermissionError(13, "Access is denied", dst)
        with mock.patch.object(th.os, "replace", other_run_was_first):
            path = th.manual_feed_zip(self.BY_HAND)
        self.assertEqual(os.listdir(self.cache), [os.path.basename(path)])
        with mock.patch.object(th.os, "replace", side_effect=PermissionError(13, "Access is denied")), \
                self.assertRaises(PermissionError):   # guard: nothing there to use
            th.manual_feed_zip(dict(self.BY_HAND, id="other"))

    def test_a_parking_reply_that_cannot_be_stored_is_used(self):
        box, w = {"min_lat": 43.5, "min_lon": -79.6, "max_lat": 43.6, "max_lon": -79.5}, []
        with mock.patch.object(th, "http_get", return_value=b'{"elements": [{"id": 1}]}'), \
                mock.patch.object(th.os, "replace", side_effect=PermissionError(13, "Access is denied")):
            self.assertEqual(th.overpass_parking(box, w), [{"id": 1}])
        self.assertEqual((w, os.listdir(self.cache)), ([], []))


class DayOffWording(Downloads):
    """A file without service on a day inside its dates is not said to miss that day."""

    def test_the_day_off_and_the_copy_used_instead(self):
        day_off = {"calendar_dates.txt": "service_id,date,exception_type\nALL,20261012,2\n"}
        self.web.pages.update({URL: daily("20260901", "20261231", extra=day_off), MIRROR: daily(*OLD)})
        path, w = self.choose(MON, urls=(URL, MIRROR))
        self.assertEqual(path, th._feed_cache_path("t", MIRROR))   # kept: a copy can know a holiday service
        self.assertNotIn("covers 2026-09-01..2026-12-31, not 2026-10-12", w[0])
        self.assertIn("shows no service on 2026-10-12", w[0])
        self.assertIn("check the operator's schedule", w[0])

    def test_a_file_that_ended_is_still_said_to_miss_the_day(self):   # guard
        self.web.pages.update({URL: daily(*OLD), MIRROR: daily(*NEW)})
        _path, w = self.choose(dt.date(2026, 10, 20), urls=(URL, MIRROR))
        self.assertIn("covers 2026-09-01..2026-10-17, not 2026-10-20", w[0])
        self.assertNotIn("disagree", w[0])


# ------------------------------------------------------------------------------------------------ service days

EMPTY = {"calendar_dates.txt": "service_id,date,exception_type\n" + "".join(
    "GHOST,202611%02d,1\n" % d for d in range(1, 31))}   # dates for a service no trip has


class ServiceWithoutTrips(Downloads):
    """Dates of a service that no trip uses do not count as service."""

    def test_the_file_ends_with_its_last_trip(self):
        p = daily(*OLD, extra=EMPTY)
        self.assertEqual(th.feed_check(p, dt.date(2026, 11, 10), []),
                         (False, [dt.date(2026, 9, 1), dt.date(2026, 10, 17)], True))
        net = th.Network()
        info = th.load_feed(net, "t", "test", p, dt.date(2026, 11, 10), hms(9, 0), hms(12, 0))
        self.assertEqual((info["service_to"], info["active_services_on_date"]), ("2026-10-17", 0))
        self.assertTrue([w for w in net.warnings if "NO service on 2026-11-10" in w], net.warnings)

    def test_a_calendar_row_without_trips(self):
        p = feed([("1", "WK", "t1", "C")], [("t1", "10:00:00", "10:00:00", "A", 1, 0, 0),
                                            ("t1", "10:30:00", "10:30:00", "C", 2, 0, 0)],
                 calendar=[("WK", 1, 1, 1, 1, 1, 0, 0, "20260901", "20261017"),
                           ("GHOST", 1, 1, 1, 1, 1, 1, 1, "20260101", "20271231")])
        self.assertEqual(th.feed_check(p, dt.date(2026, 10, 17), []),
                         (False, [dt.date(2026, 9, 1), dt.date(2026, 10, 17)], True))

    def test_the_next_address_is_tried(self):
        self.web.pages.update({URL: daily(*OLD, extra=EMPTY), MIRROR: daily(*NEW)})
        path, w = self.choose(dt.date(2026, 11, 10), urls=(URL, MIRROR))
        self.assertEqual(path, th._feed_cache_path("t", MIRROR))
        self.assertIn("covers 2026-09-01..2026-10-17, not 2026-11-10", w[0])

    def test_a_holiday_never_takes_over_an_empty_sunday(self):
        ghost = "service_id,date,exception_type\nGHOST,20261011,1\n"   # the Sunday before Thanksgiving Monday
        p = feed([("1", "WK", "t1", "C"), ("1", "SU", "t2", "C")],
                 [("t1", "10:00:00", "10:00:00", "A", 1, 0, 0), ("t1", "10:30:00", "10:30:00", "C", 2, 0, 0),
                  ("t2", "11:00:00", "11:00:00", "A", 1, 0, 0), ("t2", "11:30:00", "11:30:00", "C", 2, 0, 0)],
                 calendar=[("WK", 1, 1, 1, 1, 1, 0, 0, "20260901", "20261231"),
                           ("SU", 0, 0, 0, 0, 0, 0, 1, "20261018", "20261231")], extra={"calendar_dates.txt": ghost})
        self.assertEqual(th.holiday_substitute(th.GtfsZip(p), MON, "sunday"), {"SU"})

    def test_trips_are_read_once_per_open_file(self):   # a large trips.txt must not be read for each question
        p = daily(*OLD)
        gz, read = th.GtfsZip(p), []
        real = gz.table
        gz.table = lambda name: read.append(name) or real(name)
        for day in (MON, SUN, dt.date(2026, 11, 1)):
            th.active_services(gz, [day])
        self.assertEqual(read.count("trips.txt"), 1)


NIGHT = [("d1", "10:00:00", "10:30:00"), ("n1", "24:30:00", "25:00:00")]   # a day trip and one at 00:30 the next day


class NightsAtAPeriodChange(Downloads):
    """The first night of a new timetable keeps the last runs of the old one, and the last night the first runs of
    the new one: that one day comes from the other file, or a warning says it is missing."""

    def setUp(self):
        super().setUp()
        self.old, self.new = daily(*OLD, *NIGHT), daily(*NEW, *NIGHT)

    def boards(self, res):
        return [lg["depart"] for lg in res["transit_only"]["legs"] if lg["type"] == "ride"]

    def test_last_nights_run_comes_from_the_copy_kept(self):
        self.download(self.old)
        old_day = self.age(60)
        self.download(self.new)
        res = self.plan(["--depart", "2026-10-18 00:10"])
        self.assertEqual(self.boards(res), [hms(0, 30)])
        w = [x for x in res["warnings"] if "2026-10-17" in x]
        self.assertEqual(len(w), 1, res["warnings"])
        for part in ("Test Transit", "starts on 2026-10-18", "downloaded " + old_day, "Confirm"):
            self.assertIn(part, w[0])

    def test_or_from_another_listed_address_in_either_order(self):
        self.web.pages.update({URL: self.new, MIRROR: self.old})
        for urls in ((URL, MIRROR), (MIRROR, URL)):
            with self.subTest(first=urls[0]):
                res = self.plan(["--depart", "2026-10-18 00:10"], urls=urls)
                self.assertEqual(self.boards(res), [hms(0, 30)])
                self.assertTrue([x for x in res["warnings"] if "another copy (%s)" % MIRROR in x], res["warnings"])

    def test_without_another_copy_the_gap_is_said(self):
        self.web.pages[URL] = daily(*NEW, ("n1", "24:30:00", "25:00:00"), ("e1", "01:30:00", "02:00:00"))
        res = self.plan(["--depart", "2026-10-18 00:10"])
        self.assertEqual(self.boards(res), [hms(1, 30)])
        w = [x for x in res["warnings"] if "2026-10-17" in x]
        self.assertEqual(len(w), 1, res["warnings"])
        for part in ("starts on 2026-10-18", "missing", "Check the operator's schedule"):
            self.assertIn(part, w[0])
        self.assertEqual(self.web.asked, [URL])

    def test_later_in_the_day_there_is_nothing_to_say(self):   # guard
        self.web.pages.update({URL: self.new, MIRROR: self.old})
        res = self.plan(["--depart", "2026-10-18 09:45"], urls=(URL, MIRROR))
        self.assertEqual(self.boards(res), [hms(10, 0)])
        self.assertFalse([x for x in res["warnings"] if "2026-10-17" in x], res["warnings"])
        self.assertEqual(self.web.asked, [URL])   # the other file is not even downloaded

    def test_the_night_before_inside_the_dates_is_the_files_own_word(self):   # guard
        no_sat = {"calendar_dates.txt": "service_id,date,exception_type\nALL,20261017,2\n"}
        self.web.pages.update({URL: daily("20260901", "20261231", *(NIGHT + [("e1", "01:30:00", "02:00:00")]),
                                          extra=no_sat), MIRROR: self.old})
        res = self.plan(["--depart", "2026-10-18 00:10"], urls=(URL, MIRROR))
        self.assertEqual(self.boards(res), [hms(1, 30)])
        self.assertFalse([x for x in res["warnings"] if "2026-10-17" in x], res["warnings"])

    def test_the_last_night_goes_on_with_the_new_file(self):
        early = ("e1", "00:40:00", "01:10:00")
        self.web.pages.update({URL: daily(*OLD, ("d1", "10:00:00", "10:30:00")), MIRROR: daily(*NEW, early)})
        res = self.plan(["--depart", "2026-10-17 23:30"], urls=(URL, MIRROR))
        self.assertEqual(self.boards(res), [hms(24, 40)])
        w = [x for x in res["warnings"] if "2026-10-18" in x]
        self.assertEqual(len(w), 1, res["warnings"])
        self.assertIn("ends on 2026-10-17", w[0])

    def test_the_last_night_without_another_copy(self):
        self.web.pages[URL] = daily(*OLD, ("d1", "23:50:00", "24:20:00"))
        res = self.plan(["--depart", "2026-10-17 23:30"])
        w = [x for x in res["warnings"] if "2026-10-18" in x]
        self.assertEqual(len(w), 1, res["warnings"])
        self.assertIn("missing", w[0])
        res = self.plan(["--depart", "2026-10-17 23:30", "--max-hours", "0.5"])   # guard: over at midnight
        self.assertFalse([x for x in res["warnings"] if "2026-10-18" in x], res["warnings"])

    def test_the_last_night_renews_a_cached_file_that_ends_today(self):
        self.download(daily(*OLD, ("d1", "10:00:00", "10:30:00")))
        self.cached(age_h=40)
        self.web.pages[URL], self.web.asked[:] = daily(*NEW, ("e1", "00:40:00", "01:10:00")), []
        res = self.plan(["--depart", "2026-10-17 23:30"])
        self.assertEqual(self.boards(res), [hms(24, 40)])
        self.assertEqual(self.web.asked, [URL])

    def test_one_stop_stays_one_stop(self):
        # the night bus of the old file meets a bus of the new one at B: the same stop, no walk between two copies
        def two(first, last, *rows):
            trips = sorted({(r[0][0], "ALL", r[0], "x") for r in rows})
            return feed(trips, list(rows), calendar=[("ALL", 1, 1, 1, 1, 1, 1, 1, first, last)])
        self.web.pages.update({
            URL: two(*NEW, ("m1", "00:45:00", "00:45:00", "B", 1, 0, 0), ("m1", "01:00:00", "01:00:00", "C", 2, 0, 0)),
            MIRROR: two(*OLD, ("n1", "24:30:00", "24:30:00", "A", 1, 0, 0),
                        ("n1", "24:42:00", "24:42:00", "B", 2, 0, 0))})
        res = self.plan(["--depart", "2026-10-18 00:10"], urls=(URL, MIRROR))
        self.assertEqual(res["transit_only"]["arrive"], hms(1, 0))
        self.assertFalse([lg for lg in res["transit_only"]["legs"] if lg["type"] == "walk"
                          and lg.get("to") == "Transfer B"])
        self.assertEqual(len(res["feeds"]), 1)   # one agency, one entry on the FEEDS line

    def test_only_the_missing_day_is_added(self):
        net = th.Network()
        th.load_feed(net, "t", "test", self.new, SUN, 0, hms(12, 0))
        n = len(net.conns)
        th.load_feed(net, "t", "test", daily("20260901", "20261231", *NIGHT), SUN, 0, hms(12, 0),
                     only=(dt.date(2026, 10, 17),))
        self.assertEqual([c[0] for c in net.conns[n:]], [hms(0, 30)])
        self.assertEqual((len(net.feeds), len(net.stop_name)), (1, 2))

    def test_a_holiday_the_region_file_settles_is_not_missing(self):   # guard: no service on the 17th is known
        self.web.pages[URL] = daily(*NEW, ("e1", "01:30:00", "02:00:00"))
        region_says = {"holiday_service": "none", "holiday_dates": ["2026-10-17"]}
        res = self.plan(["--depart", "2026-10-18 00:10"], extra=region_says)
        self.assertFalse([x for x in res["warnings"] if "2026-10-17" in x], res["warnings"])


class DaysOnTheRoad(unittest.TestCase):
    """A train that left days ago is found at the stops it reaches today; local files are read as before."""
    FAR = [("V", "Vancouver", 49.2827, -123.1207), ("A", "Parry Sound", 45.3390, -80.0330),
           ("C", "Toronto", 43.6453, -79.3806)]
    TIMES = [("c1", "15:00:00", "15:00:00", "V", 1, 0, 0), ("c1", "104:00:00", "104:00:00", "A", 2, 0, 0),
             ("c1", "110:29:00", "110:29:00", "C", 3, 0, 0)]

    def load(self, day, stops=FAR, **kw):
        # runs on Fridays only
        p = feed([("1", "FR", "c1", "C")], self.TIMES, stops=stops,
                 calendar=[("FR", 0, 0, 0, 0, 1, 0, 0, "20260101", "20271231")], **kw)
        net = th.Network()
        th.load_feed(net, "via", "VIA", p, day, hms(7, 0), hms(16, 0), local_tz="America/Toronto")
        return [(net.stop_name[c[2]], c[0], c[1]) for c in net.conns]

    def test_four_days_after_it_left(self):
        self.assertEqual(self.load(dt.date(2026, 10, 20)),   # a Tuesday
                         [("Parry Sound", hms(8, 0), hms(14, 29))])

    def test_not_on_other_days(self):   # guard
        for d in (18, 21, 22):
            with self.subTest(day=d):
                self.assertFalse([c for c in self.load(dt.date(2026, 10, d)) if c[0] == "Parry Sound"])

    def test_a_file_in_utc_keeps_each_days_own_clock(self):
        utc = {"agency.txt": "agency_id,agency_name,agency_url,agency_timezone\nT,VIA,http://x,UTC\n"}
        # 104:00 UTC is 04:00 in Toronto in summer and 03:00 in winter: outside this window; 110:29 is 06:29
        self.assertEqual(self.load(dt.date(2026, 10, 20), extra=utc), [])
        p = feed([("1", "FR", "c1", "C")], self.TIMES, stops=self.FAR, extra=utc,
                 calendar=[("FR", 0, 0, 0, 0, 1, 0, 0, "20260101", "20271231")])
        # the train of 30 October is on the road when the clocks go back on 1 November
        for day, at in ((dt.date(2026, 10, 20), hms(4, 0)), (dt.date(2026, 11, 24), hms(3, 0)),
                        (dt.date(2026, 11, 3), hms(3, 0))):
            net = th.Network()
            th.load_feed(net, "via", "VIA", p, day, hms(2, 0), hms(8, 0), local_tz="America/Toronto")
            self.assertEqual([c[:2] for c in net.conns], [(at, at + hms(6, 29))])

    def test_a_local_file_is_not_read_twice(self):   # guard for the time a large city file takes
        near = [("V", "West end", 43.40, -79.90), ("A", "Middle", 43.50, -79.80), ("C", "East end", 43.60, -79.40),
                ("Z", "No position", 0.0, 0.0)]
        read = []
        real = th.GtfsZip.table
        with mock.patch.object(th.GtfsZip, "table", lambda gz, name: read.append(name) or real(gz, name)):
            self.assertEqual(self.load(dt.date(2026, 10, 20), stops=near), [])
        self.assertEqual(read.count("stop_times.txt"), 1)

    def test_a_window_past_the_second_midnight(self):
        p = daily("20260901", "20261231")
        net = th.Network()
        th.load_feed(net, "t", "test", p, MON, hms(20, 0), hms(20, 0) + 48 * 3600)
        self.assertEqual([c[0] for c in net.conns], [hms(34, 0), hms(58, 0)])


class ArriveByDay(Downloads):
    """A deadline in the morning is a trip of that day, also when its window starts the evening before."""
    SAT_ONLY = [("SA", 0, 0, 0, 0, 0, 1, 0, "20261024", "20261231")]   # the season starts that Saturday
    FRI_ONLY = [("SA", 0, 0, 0, 0, 1, 0, 0, "20260901", "20261231")]

    def go(self, calendar, by, *times):
        self.empty_cache()
        rows = []
        for n, (dep, arr) in enumerate(times):
            rows += [("t%d" % n, dep, dep, "A", 1, 0, 0), ("t%d" % n, arr, arr, "C", 2, 0, 0)]
        self.web.pages[URL] = feed([("1", "SA", "t%d" % n, "C") for n in range(len(times))], rows, calendar=calendar)
        try:
            return self.plan(["--arrive-by", by, "--max-hours", "9"])["warnings"]
        except SystemExit as e:
            return str(e).split("\n")

    def test_service_on_the_day_itself_needs_no_warning(self):
        w = self.go(self.SAT_ONLY, "2026-10-24 08:45", ("08:00:00", "08:30:00"))
        self.assertFalse([x for x in w if "NO service" in x or "2026-10-23" in x], w)

    def test_the_night_before_is_named_when_the_deadline_is_early(self):
        w = self.go(self.SAT_ONLY, "2026-10-24 06:30", ("05:50:00", "06:10:00"))
        self.assertFalse([x for x in w if "NO service" in x], w)
        self.assertEqual(len([x for x in w if "any trips of 2026-10-23" in x and "missing" in x]), 1, w)

    def test_no_service_names_the_day_of_the_deadline(self):
        w = self.go(self.FRI_ONLY, "2026-10-24 08:45", ("08:00:00", "08:30:00"))
        self.assertTrue([x for x in w if "NO service on 2026-10-24" in x], w)
        self.assertFalse([x for x in w if "2026-10-23" in x], w)

    def test_a_deadline_after_midnight_belongs_to_the_evening(self):   # guard
        last = [("SA", 0, 0, 0, 0, 1, 0, 0, "20260901", "20261023")]   # also on the last evening of a file
        for calendar in (self.FRI_ONLY, last):
            w = self.go(calendar, "2026-10-24 01:30", ("23:00:00", "23:30:00"))
            self.assertFalse([x for x in w if "NO service" in x], w)

    def test_an_evening_that_does_not_matter_costs_no_download(self):
        self.web.pages.update({URL: daily(*NEW, ("d1", "08:00:00", "08:30:00")), MIRROR: daily(*OLD)})
        self.plan(["--arrive-by", "2026-10-18 08:45", "--max-hours", "9"], urls=(URL, MIRROR))
        self.assertEqual(self.web.asked, [URL])

    def test_the_file_of_that_day_is_chosen(self):
        self.web.pages.update({URL: daily(*OLD), MIRROR: daily(*NEW)})
        res = self.plan(["--arrive-by", "2026-10-18 11:00", "--max-hours", "12"], urls=(URL, MIRROR))
        self.assertEqual(res["feeds"][0]["service_from"], "2026-10-18")
        self.assertEqual(res["transit_only"]["arrive"], hms(34, 30))


# --------------------------------------------------------------------------------------------- second opinion

class SecondOpinionOutsideTheWindow(unittest.TestCase):
    """Transitous answers with its next trips, however late: when none fits, the warning says when its nearest one
    runs, and blames the clock only for answers the time asked for cannot explain."""

    def go(self, when, *trips):
        """A plan with one bus, 21:20 to 21:40 on 15 October; trips: (start, end) of Transitous' answers, in UTC."""
        its = [{"legs": [{"mode": "BUS", "agencyName": "Night Bus", "routeShortName": "9", "startTime": a + ":00Z",
                          "endTime": b + ":00Z", "from": {"name": "A"}, "to": {"name": "C"}}]} for a, b in trips]
        p = daily("20260901", "20261231", ("t1", "21:20:00", "21:40:00"))
        with mock.patch.object(th, "http_get", return_value=json.dumps({"itineraries": its}).encode()):
            res = run(ENDS + ["--feed", "t=" + p, "--crosscheck", "--max-hours", "4"] + BASE + when)
        return res, [w for w in res["warnings"] if "Transitous" in w]

    def test_only_trips_of_the_next_morning(self):
        res, w = self.go(["--depart", "2026-10-15 21:00"], ("2026-10-16T07:00", "2026-10-16T13:33"),
                         ("2026-10-16T05:24", "2026-10-16T11:53"))
        self.assertEqual(len(w), 1, w)   # one line, however many hubs were asked
        self.assertIn("from the origin its first leaves Fri 01:24 and arrives Fri 07:53", w[0])
        self.assertNotIn("time zone", w[0])
        self.assertIn("operator's own schedule", w[0])
        self.assertEqual(res["crosscheck"]["transit_only"]["verdict"], "no itinerary found")

    def test_arrive_by_only_trips_of_the_day_before(self):
        _res, w = self.go(["--arrive-by", "2026-10-15 22:00"], ("2026-10-14T20:00", "2026-10-14T20:40"),
                          ("2026-10-14T22:10", "2026-10-14T22:50"))
        self.assertEqual(len(w), 1, w)
        self.assertIn("from the origin its last leaves Wed 18:10 and arrives Wed 18:50", w[0])
        self.assertNotIn("time zone", w[0])

    def test_trips_before_the_time_asked_still_point_to_the_clock(self):   # guard
        _res, w = self.go(["--depart", "2026-10-15 21:00"], ("2026-10-15T20:00", "2026-10-15T20:40"))
        self.assertTrue(w and all("time zone problem?" in x for x in w), w)

    def test_trips_after_the_deadline_still_point_to_the_clock(self):   # guard
        _res, w = self.go(["--arrive-by", "2026-10-15 22:00"], ("2026-10-16T04:00", "2026-10-16T04:40"))
        self.assertTrue(w and all("time zone problem?" in x for x in w), w)

    def test_a_guessed_clock_is_still_questioned(self):   # guard
        real = th.transitous
        with mock.patch.object(th, "transitous", lambda *a: (real(*a)[0], "machine clock")):
            _res, w = self.go(["--depart", "2026-10-15 21:00"], ("2026-10-16T05:24", "2026-10-16T11:53"))
        self.assertTrue(w and all("time zone problem?" in x for x in w), w)

    def test_a_trip_in_the_window_is_compared(self):   # guard
        res, w = self.go(["--depart", "2026-10-15 21:00"], ("2026-10-16T01:20", "2026-10-16T01:40"),
                         ("2026-10-16T05:24", "2026-10-16T11:53"))
        self.assertEqual((w, res["crosscheck"]["transit_only"]["verdict"]), ([], "agrees"))


if __name__ == "__main__":
    unittest.main()
