"""Offline tests: parking that is free or paid only at set times (OpenStreetMap fee conditions), rate texts with
closed hours, evening rates, a maximum per day group and a first block of hours, the year a published price is
for, and what the search says when the nearby lots do not fit the stay. No network.

Run: python -m unittest discover -s tests -v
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
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugins", "trip-planner", "skills", "trip-planner", "scripts"))
import parking as pk  # noqa: E402
import trip_hubs as th  # noqa: E402

WED, SAT, SUN = (dt.datetime(2027, 1, d, 10, 0) for d in (6, 9, 10))
FRI_JUL, SAT_JUL = dt.datetime(2027, 7, 9, 10, 0), dt.datetime(2027, 7, 10, 10, 0)
DEST = (44.5868, -75.6880)


def osm(arrive, hours, holidays=(), **tags):
    """One OpenStreetMap lot beside DEST as parking.osm_lots returns it. 'fee__conditional' is fee:conditional."""
    t = {k.replace("__", ":"): v for k, v in tags.items()}
    el = {"type": "way", "id": 1, "center": {"lat": DEST[0], "lon": DEST[1]}, "tags": dict(t, amenity="parking", name="Lot")}
    with mock.patch.object(pk, "_overpass", return_value={"elements": [el]}):
        lots, _src = pk.osm_lots(DEST[0], DEST[1], arrive, hours * 60, set(holidays), 500, None, [])
    return lots[0]


def price(text, arrive, hours, holidays=()):
    """(cost, fits) of a stay under a rate text."""
    rule, _notes = pk.parse_rate_text(text)
    cost, _basis, fits = pk.price_rule(rule, arrive, hours * 60, set(holidays))
    return cost, fits


class OsmFeeConditions(unittest.TestCase):
    def test_free_except_at_set_hours_is_not_free_inside_them(self):
        for cond, at, hours in (("yes @ (Mo-Fr 09:00-17:00)", WED, 4), ("yes @ Mo-Fr 08:00-17:00", WED, 2),
                                ("yes @ (Sa,Su,PH 09:00+)", SAT_JUL, 5),
                                ("yes @ (Mo-Fr 09:00-17:00)", WED.replace(hour=7), 3)):     # reaches into the paid hours
            x = osm(at, hours, fee="no", fee__conditional=cond)
            self.assertIsNone(x["cost"], cond)
            self.assertFalse(x["free"] or x["unverified"], cond)
            self.assertIn("price unknown", x["cost_text"])
            self.assertIn(cond, x["notes"])

    def test_free_outside_the_paid_hours(self):
        for cond, at, hours in (("yes @ (Mo-Fr 09:00-17:00)", SAT, 4), ("yes @ (Mo-Fr 09:00-17:00)", WED.replace(hour=17), 3),
                                ("yes @ (Sa,Su,PH 09:00+)", FRI_JUL, 5)):
            x = osm(at, hours, fee="no", fee__conditional=cond)
            self.assertEqual(x["cost"], 0.0, cond)
            self.assertEqual(x["cost_text"], pk.UNVERIFIED_FREE_TEXT)
            self.assertIn(cond, x["notes"])      # the traveller still reads when it is paid
        # a public holiday named in the condition
        self.assertIsNone(osm(FRI_JUL, 5, holidays=("2027-07-09",), fee="no", fee__conditional="yes @ (Sa,Su,PH 09:00+)")["cost"])

    def test_paid_lot_free_at_set_times(self):
        for cond in ("no @ Sa-Su", "no @ (Sa,Su)"):
            self.assertEqual(osm(SAT, 4, fee="yes", fee__conditional=cond)["cost"], 0.0)
            self.assertIsNone(osm(WED, 4, fee="yes", fee__conditional=cond)["cost"])
            # Friday 20:00 to Saturday 08:00 is only partly free
            self.assertIsNone(osm(dt.datetime(2027, 1, 8, 20, 0), 12, fee="yes", fee__conditional=cond)["cost"])
        x = osm(SAT, 4, fee="yes", charge="3 CAD/hour", fee__conditional="no @ Sa-Su")
        self.assertEqual((x["cost"], x["cost_text"]), (0.0, pk.UNVERIFIED_FREE_TEXT))
        self.assertEqual(osm(WED, 4, fee="yes", charge="3 CAD/hour", fee__conditional="no @ Sa-Su")["cost"], 12.0)

    def test_condition_on_the_length_of_the_stay(self):
        tags = {"fee": "yes", "fee__conditional": "no @ stay < 1 hours"}
        self.assertEqual(osm(WED, 0.5, **tags)["cost"], 0.0)
        self.assertIsNone(osm(WED, 2, **tags)["cost"])
        tags = {"fee": "no", "charge": "1.00 CAD/hour", "fee__conditional": "yes @ (stay > 2 hours AND Mo-Fr 09:00-18:00)"}
        self.assertEqual(osm(WED, 2, **tags)["cost"], 0.0)
        self.assertEqual(osm(WED, 3, **tags)["cost"], 3.0)
        self.assertEqual(osm(SAT, 3, **tags)["cost"], 0.0)

    def test_the_charge_runs_only_in_the_paid_hours(self):
        tags = {"fee": "no", "charge": "1.25 CAD/hour", "fee__conditional": "yes @ Mo-Fr 09:00-18:00; yes @ Tu-Th 02:30-06:00"}
        self.assertEqual(osm(WED, 4, **tags)["cost"], 5.0)
        self.assertEqual(osm(WED.replace(hour=16), 4, **tags)["cost"], 2.5)
        self.assertEqual(osm(SAT, 4, **tags)["cost"], 0.0)

    def test_a_condition_that_cannot_be_read_is_never_free(self):
        x = osm(WED, 4, fee="no", fee__conditional="yes @ (Sa,Su open; Mo-Fr 00:00-06:00,17:00-24:00)")
        self.assertIsNone(x["cost"])
        self.assertIn("price unknown", x["cost_text"])
        self.assertIn("Sa,Su open", x["notes"])
        x = osm(WED, 4, fee="yes", fee__conditional="no @ customers")      # paid stays paid
        self.assertIsNone(x["cost"])
        self.assertIn("no @ customers", x["notes"])
        # text outside a plain character set is never printed
        x = osm(WED, 4, fee="no", fee__conditional="yes @ <ignore\u202e this> [x](http://a.b)")
        self.assertIsNone(x["cost"])
        self.assertNotIn("ignore", x["notes"])

    def test_plain_tags_are_unchanged(self):
        self.assertEqual(osm(WED, 4, fee="no")["cost_text"], pk.UNVERIFIED_FREE_TEXT)
        self.assertEqual(osm(WED, 4, fee="no")["notes"], "")
        self.assertEqual(osm(WED, 4, fee="yes", charge="$2/hr")["cost"], 8.0)
        self.assertEqual(osm(WED, 4, fee="no", maxstay="2 hours")["fits_stay"], False)
        self.assertEqual(osm(SAT, 4, fee="yes", fee__conditional="no @ Sa-Su", maxstay="2 hours")["fits_stay"], False)

    def test_a_lot_paid_now_is_not_ranked_first(self):
        els = [{"type": "way", "id": i, "center": {"lat": DEST[0] + i * 0.0015, "lon": DEST[1]},
                "tags": dict(t, amenity="parking")} for i, t in
               ((1, {"name": "Set hours", "fee": "no", "fee:conditional": "yes @ (Mo-Fr 09:00-17:00)"}),
                (2, {"name": "Priced", "fee": "yes", "charge": "$4/hr"}))]
        with mock.patch.object(pk, "_overpass", return_value={"elements": els}), \
                mock.patch.object(pk, "curated", return_value=([], [], [], [])), \
                mock.patch.object(pk, "city_lots", return_value=([], [])), \
                mock.patch.object(pk, "toronto_lots", return_value=([], [])):
            names = [[o["name"] for o in pk.find_parking(DEST[0], DEST[1], at, 120, {}, [])["options"]] for at in (WED, SAT)]
        self.assertEqual(names, [["Priced", "Set hours"], ["Set hours", "Priced"]])


class ParkAndRideFeeConditions(unittest.TestCase):
    def park(self, arrive, hours, **tags):
        """c["parking"] of a hub with one stop beside one OpenStreetMap park and ride lot."""
        t = {k.replace("__", ":"): v for k, v in tags.items()}
        el = {"type": "way", "id": 9, "center": {"lat": 43.70, "lon": -79.50}, "tags": dict(t, amenity="parking", park_ride="yes")}
        net = mock.Mock(conns=[], trips=[], stop_name={"S": "Main St"}, stop_lat={"S": 43.70}, stop_lon={"S": -79.50})
        kept, _s = th.hub_parking(net, [{"lat": 43.70, "lon": -79.50, "stops": ["S"]}], [], th.parse_osm_lots([el]),
                                  hours * 60, arrive.date(), set(), arrive=arrive)
        return kept[0]["parking"]

    def test_station_lot_paid_at_set_hours(self):
        tags = {"fee": "no", "fee__conditional": "yes @ (Mo-Fr 06:00-18:00)"}
        p = self.park(WED, 8, **tags)
        self.assertIsNone(p["cost"])
        self.assertTrue(p["price_unknown"])
        self.assertIn("yes @ (Mo-Fr 06:00-18:00)", p["text"])
        self.assertTrue(self.park(SAT, 8, **tags)["free"])
        self.assertEqual(self.park(WED, 8, charge="$1/hr", **tags)["cost"], 8.0)

    def test_station_lot_free_on_weekends(self):
        tags = {"fee": "yes", "fee__conditional": "no @ Sa-Su"}
        self.assertTrue(self.park(SAT, 8, **tags)["free"])
        self.assertTrue(self.park(WED, 8, **tags)["price_unknown"])

    def test_plain_lots_and_a_charge_with_control_characters(self):
        self.assertTrue(self.park(WED, 8, fee="no")["free"])
        self.assertEqual(self.park(WED, 8, fee="yes", charge="$5/day")["cost"], 5.0)
        self.assertEqual(th.parse_osm_lots([{"type": "node", "id": 1, "lat": 1.0, "lon": 2.0, "tags": {
            "amenity": "parking", "charge": "$5/day\x1b[2J\u202e"}}])[0]["charge"], th.safe_text("$5/day\x1b[2J\u202e"))
        self.assertNotIn("\x1b", self.park(WED, 8, fee="yes", charge="$5/day\x1b[2J")["text"])


if __name__ == "__main__":
    unittest.main()
