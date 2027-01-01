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
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_engine import hms, pin_clock, th  # noqa: E402  (test_engine adds the scripts folder)
from test_review_gtfs import feed  # noqa: E402

_CLOCK = pin_clock()   # Mon 2026-10-12 12:00 in Toronto


def setUpModule():
    _CLOCK.start()


def tearDownModule():
    _CLOCK.stop()


def hours(td):
    return td.total_seconds() / 3600.0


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

    def test_an_unknown_zone_never_matches(self):   # guard: the computer's own clock says nothing about a zone
        with mock.patch.object(th, "_zoneinfo", return_value=None):
            self.assertFalse(th.same_clock("America/Nowhere", "America/Elsewhere", dt.date(2026, 12, 15)))

    def trips(self, day, agency_tz, local_tz):
        p = feed([("1", "WK", "t1", "C")], [("t1", "10:00:00", "10:00:00", "A", 1, 0, 0),
                                            ("t1", "10:30:00", "10:30:00", "C", 2, 0, 0)],
                 calendar=[("WK", 1, 1, 1, 1, 1, 1, 1, "20260101", "20271231")],
                 extra={"agency.txt": "agency_id,agency_name,agency_url,agency_timezone\nT,T,http://x,%s\n" % agency_tz})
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


if __name__ == "__main__":
    unittest.main()
