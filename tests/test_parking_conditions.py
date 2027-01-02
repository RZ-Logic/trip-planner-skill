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
    el = {"type": "way", "id": 1, "center": {"lat": DEST[0], "lon": DEST[1]},
          "tags": dict(t, amenity="parking", name="Lot")}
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
                                ("yes @ (Mo-Fr 09:00-17:00)", WED.replace(hour=7), 3)):     # reaches the paid hours
            x = osm(at, hours, fee="no", fee__conditional=cond)
            self.assertIsNone(x["cost"], cond)
            self.assertFalse(x["free"] or x["unverified"], cond)
            self.assertIn("price unknown", x["cost_text"])
            self.assertIn(cond, x["notes"])

    def test_free_outside_the_paid_hours(self):
        for cond, at, hours in (("yes @ (Mo-Fr 09:00-17:00)", SAT, 4),
                                ("yes @ (Mo-Fr 09:00-17:00)", WED.replace(hour=17), 3),
                                ("yes @ (Sa,Su,PH 09:00+)", FRI_JUL, 5)):
            x = osm(at, hours, fee="no", fee__conditional=cond)
            self.assertEqual(x["cost"], 0.0, cond)
            self.assertEqual(x["cost_text"], pk.UNVERIFIED_FREE_TEXT)
            self.assertIn(cond, x["notes"])      # the traveller still reads when it is paid
        # a public holiday named in the condition
        self.assertIsNone(osm(FRI_JUL, 5, holidays=("2027-07-09",), fee="no",
                              fee__conditional="yes @ (Sa,Su,PH 09:00+)")["cost"])

    def test_paid_lot_free_at_set_times(self):
        for cond in ("no @ Sa-Su", "no @ (Sa,Su)"):
            self.assertEqual(osm(SAT, 4, fee="yes", fee__conditional=cond)["cost"], 0.0)
            self.assertIsNone(osm(WED, 4, fee="yes", fee__conditional=cond)["cost"])
            # Friday 20:00 to Saturday 08:00 is only partly free
            self.assertIsNone(osm(dt.datetime(2027, 1, 8, 20, 0), 12, fee="yes", fee__conditional=cond)["cost"])
        x = osm(SAT, 4, fee="yes", charge="3 CAD/hour", fee__conditional="no @ Sa-Su")
        self.assertEqual((x["cost"], x["cost_text"]), (0.0, pk.UNVERIFIED_FREE_TEXT))
        self.assertEqual(osm(WED, 4, fee="yes", charge="3 CAD/hour", fee__conditional="no @ Sa-Su")["cost"], 12.0)
        # another clause that charges during the stay, or that cannot be read, wins over the free one
        for more in ("yes @ Sa 12:00-18:00", "yes @ (Sep 16 - May 14)"):
            self.assertIsNone(osm(SAT, 4, fee="yes", fee__conditional="no @ Sa-Su; " + more)["cost"], more)

    def test_paid_hours_that_name_holidays(self):
        # a holiday Saturday under "Mo-Fr,PH": paid, so the hourly price must not vanish on the weekend
        x = osm(SAT, 4, holidays=("2027-01-09",), fee="no", charge="1 CAD/hour",
                fee__conditional="yes @ (Mo-Fr,PH 09:00-17:00)")
        self.assertEqual(x["cost"], 4.0)

    def test_condition_on_the_length_of_the_stay(self):
        tags = {"fee": "yes", "fee__conditional": "no @ stay < 1 hours"}
        self.assertEqual(osm(WED, 0.5, **tags)["cost"], 0.0)
        self.assertIsNone(osm(WED, 2, **tags)["cost"])
        tags = {"fee": "no", "charge": "1.00 CAD/hour",
                "fee__conditional": "yes @ (stay > 2 hours AND Mo-Fr 09:00-18:00)"}
        self.assertEqual(osm(WED, 2, **tags)["cost"], 0.0)
        self.assertEqual(osm(WED, 3, **tags)["cost"], 3.0)
        self.assertEqual(osm(SAT, 3, **tags)["cost"], 0.0)

    def test_the_charge_runs_only_in_the_paid_hours(self):
        tags = {"fee": "no", "charge": "1.25 CAD/hour",
                "fee__conditional": "yes @ Mo-Fr 09:00-18:00; yes @ Tu-Th 02:30-06:00"}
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
            names = [[o["name"] for o in pk.find_parking(DEST[0], DEST[1], at, 120, {}, [])["options"]]
                     for at in (WED, SAT)]
        self.assertEqual(names, [["Priced", "Set hours"], ["Set hours", "Priced"]])


class ParkAndRideFeeConditions(unittest.TestCase):
    def park(self, arrive, hours, blocks=(), **tags):
        """c["parking"] of a hub with one stop beside one OpenStreetMap park and ride lot."""
        t = {k.replace("__", ":"): v for k, v in tags.items()}
        el = {"type": "way", "id": 9, "center": {"lat": 43.70, "lon": -79.50},
              "tags": dict(t, amenity="parking", park_ride="yes")}
        net = mock.Mock(conns=[(0, 60, "S", "S", 0)] if blocks else [], trips=[(0, "Rail", "", "", 2)],
                        stop_name={"S": "Main St"}, stop_lat={"S": 43.70}, stop_lon={"S": -79.50})
        kept, _s = th.hub_parking(net, [{"lat": 43.70, "lon": -79.50, "stops": ["S"]}], blocks, th.parse_osm_lots([el]),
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

    def test_station_without_free_parking_is_never_free(self):
        block = {"agencies": [{"agency": "Rail", "price": {"free": True}, "text": "free",
                               "no_free_parking": ["Main St"]}]}
        p = self.park(SAT, 8, blocks=[block], fee="yes", fee__conditional="no @ Sa-Su")
        self.assertTrue(p["price_unknown"])
        self.assertIn("no free parking at this station", p["text"])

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


class RateTexts(unittest.TestCase):
    """Rate texts from open data and OpenStreetMap, priced for stays on Wednesday Jan 6 and the weekend after it."""

    def check(self, rows):
        for text, at, hours, want in rows:
            with self.subTest(text=text, at=str(at), hours=hours):
                cost, fits = price(text, at, hours)
                self.assertEqual(cost if fits else "closed", want)

    def test_evening_price_beside_an_hourly_rate(self):
        """An evening or overnight price must not make the daytime free."""
        self.check([
            ("$5/hour, $20 max, $10 flat 6pm-6am", WED, 4, 20.0),
            ("$5/hour, $20 max, $10 flat 6pm-6am", WED, 2, 10.0),
            ("$5 per hour; evening flat rate $12 (6pm to 6am)", WED, 2, 10.0),
            ("$5/hr. Evenings $10 (6pm-12am)", WED, 2, 10.0),
            ("$5/hr. Evenings $10 (6pm-12am)", WED.replace(hour=19), 2, 10.0),
            ("$5/hour, $10 max 6pm-6am", WED, 2, 10.0), ("$5/hr, $3/hr 6pm-6am", WED, 2, 10.0),
            ("$5/hr, $3/hr 6pm-6am", WED.replace(hour=19), 2, 6.0),
            ("$0.75 per 15 min, $9 max until 6pm, $5 max 6pm-6am", WED, 4, 9.0),
            ("$5/hr, $10 flat 6pm-6am, free Sundays", SUN, 2, 0.0),
            ("$5/hr, $10 flat 6pm-6am, free Sundays", WED, 2, 10.0)])

    def test_daytime_prices_do_not_start_charging_evenings(self):
        self.check([
            ("$2/hr, $10 max 8am-6pm", WED.replace(hour=19), 2, 0.0),
            ("$2/hr, $10 max 8am-6pm", WED, 2, 4.0),
            ("$3/hr 7am-7pm, $8 flat 7pm-7am", WED, 4, 12.0),
            ("$3/hr, $10 after 5pm", WED, 4, 12.0),
            ("$5 after 6pm", WED, 2, None),
            ("$2/hr, 6pm-midnight", WED, 2, 0.0), ("$5/hr 8am-6pm, $3/hr 6pm-6am", WED, 2, 10.0)])

    def test_closed_hours_are_not_paid_hours(self):
        late = WED.replace(hour=22)
        self.check([
            ("$4/hr, $16 max, closed 2am-6am", WED, 4, 16.0),
            ("$3/hr, closed midnight to 6am", WED, 2, 6.0),
            ("$3/hr, closed midnight to 6am", late, 4, "closed"),
            ("$3/hr, $12 max. Lot closed 11pm-6am", WED, 2, 6.0),
            ("$2/hr, no parking 2am-6am", WED, 2, 4.0),
            ("$2/hr, no parking 2am-6am", late, 8, "closed"),
            ("$2/hr, 2am-6am closed", WED, 2, 4.0),
            ("$2/hr, 2am-6am closed", late, 8, "closed"),
            ("$4/hr, reserved for permit holders 8am-4pm", WED, 2, "closed"),
            ("$4/hr, reserved for permit holders 8am-4pm", WED.replace(hour=17), 2, 8.0),
            ("$2/hr, no parking 7am-9am and 4pm-6pm Mon-Fri", WED, 2, 4.0),
            ("$2/hr, no parking 7am-9am and 4pm-6pm Mon-Fri", WED.replace(hour=15), 2, "closed"),
            ("$2/hr, no parking 7am-9am and 4pm-6pm Mon-Fri", SAT.replace(hour=15), 2, 4.0),
            ("Closed 2am-6am, 8am-6pm $2/hr", WED, 2, 4.0),
            ("Closed 2am-6am, 8am-6pm $2/hr", WED.replace(hour=19), 2, 0.0),
            ("$2/hr, closed Mon-Fri 7am-9am", WED, 2, 4.0),
            ("$2/hr, closed Mon-Fri 7am-9am", WED.replace(hour=8), 2, "closed"),
            ("$2/hr, closed Mon-Fri 7am-9am", SAT.replace(hour=8), 2, 4.0),
            ("$2/hr, closed 7am-9am Mon-Fri", SAT.replace(hour=8), 2, 4.0),
            ("$2/hr, closed 7am-9am Mon-Fri", WED, 2, 4.0)])

    def test_closed_days(self):
        self.check([(text, at, 2, want) for text, days in (
            ("$2/hr, closed Sundays", "sun"), ("$2/hr, closed on weekends", "both"), ("$2/hr, Sundays closed", "sun"),
            ("$2/hr; Sa,Su closed", "both"), ("$2/hr, closed Sat and Sun", "both"))
            for at, want in ((WED, 4.0), (SAT, "closed" if days == "both" else 4.0), (SUN, "closed"))])
        self.check([("$2/hr 8am-6pm, closed Sundays", WED, 2, 4.0), ("$2/hr 8am-6pm, closed Sundays", SUN, 2, "closed"),
                    ("Mon-Sat 8am-6pm $2/hr, closed Sundays", SAT, 2, 4.0)])

    def test_except_days_are_unpaid(self):
        self.check([("$2/hr except Sundays", WED, 2, 4.0), ("$2/hr except Sundays", SUN, 2, 0.0),
                    ("$10 per day except weekends", WED, 2, 10.0), ("$10 per day except weekends", SAT, 2, 0.0),
                    ("$2/hr 8am-6pm except Sundays", SAT, 2, 4.0), ("$2/hr 8am-6pm except Sundays", SUN, 2, 0.0)])
        self.assertEqual(price("$2/hr except holidays", WED, 2, ("2027-01-06",)), (0.0, True))
        self.assertEqual(price("$2/hr except holidays", WED, 2), (4.0, True))

    def test_except_days_with_a_price_of_their_own(self):
        """A price right after the days left out is the price of those days, not free parking."""
        self.check([
            ("$3 per hour, $12 max, except Sundays $5 flat", WED, 2, 6.0),
            ("$3 per hour, $12 max, except Sundays $5 flat", WED, 9, 12.0),
            ("$3 per hour, $12 max, except Sundays $5 flat", SUN, 2, 5.0),
            ("$3/hr except Sundays $5 flat, $12 max", WED, 9, 12.0),
            ("$3/hr except Sundays $5 flat, $12 max", SUN, 2, 5.0),
            ("Daily $12 except weekends $5", WED, 2, 12.0), ("Daily $12 except weekends $5", SAT, 2, 5.0),
            ("$12 per day except Sundays: $5", WED, 2, 12.0), ("$12 per day except Sundays: $5", SUN, 2, 5.0),
            ("$2/hr except weekends ($5 flat)", WED, 2, 4.0), ("$2/hr except weekends ($5 flat)", SAT, 2, 5.0),
            ("$2/hr 8am-6pm except Saturdays $1/hr", WED, 2, 4.0),
            ("$2/hr 8am-6pm except Saturdays $1/hr", SAT, 2, 2.0),
            ("$2/hr Mon-Fri except Fridays $3/hr", WED, 2, 4.0),
            ("$2/hr Mon-Fri except Fridays $3/hr", WED.replace(day=8), 2, 6.0),
            ("$2/hr, $12 daily except weekends $5", WED, 9, 12.0), ("$2/hr, $12 daily except weekends $5", SAT, 9, 5.0),
            # not read in full: unknown, never free
            ("$2/hr except Sundays and holidays $5", WED, 2, None),
            ("$2/hr except Sundays and holidays $5", SUN, 2, 5.0),
            # the only price there is belongs to the other days
            ("Mon-Fri 8am-6pm except holidays $2/hr", WED, 2, 4.0),
            ("Mon-Sat except Wednesdays $2/hr", SAT, 2, 4.0), ("Mon-Sat except Wednesdays $2/hr", WED, 2, 0.0),
            # the price after the comma is not the price of those days
            ("$2/hr except Sundays, $10 max", WED, 9, 10.0), ("$2/hr except Sundays, $10 max", SUN, 2, 0.0)])
        rule, _notes = pk.parse_rate_text("Mon-Fri 8am-6pm except holidays $2/hr")
        self.assertEqual(pk.price_rule(rule, WED, 120, [WED.date().isoformat()])[0], 0.0)

    def test_a_price_for_the_days_after_a_window(self):
        """ "Mon-Fri $2/hr 8am-6pm; Sat $1/hr": the last price is Saturday's, and Saturday is not free."""
        self.check([(text, at, 2, want) for text, sat, sun in (
            ("Mon-Fri $2/hr 8am-6pm; Sat $1/hr", 2.0, 0.0), ("$2/hr Mon-Fri 8am-6pm, Sat $1/hr", 2.0, 0.0),
            ("Weekdays $2/hr 8am-6pm; Weekends $1/hr", 2.0, 2.0), ("Mon-Fri $2/hr 8am-6pm; weekends $5", 5.0, 5.0))
            for at, want in ((WED, 4.0), (SAT, sat), (SUN, sun))])
        # days that belong to the window before them
        self.check([("9am-6pm, Mon-Sat $2/hr", WED, 2, 4.0), ("9am-6pm, Mon-Sat $2/hr", SUN, 2, 0.0),
                    ("$2/hr 9am-6pm Mon-Sat, $10 max", WED, 9, 10.0)])

    def test_a_permit_with_a_price_is_for_sale(self):
        evening = WED.replace(hour=19)
        self.check([
            ("Evening permit parking 5pm-7am $6", evening, 2, 6.0), ("$6 permit parking 5pm-7am", evening, 2, 6.0),
            ("Daily vehicle permit required 8am-10pm, $21", WED, 4, 21.0),
            ("Visitor permit required 8am-5pm, $8 per day", WED, 4, 8.0),
            ("Permit parking Mon-Fri 8am-5pm $7", WED, 2, 7.0),
            ("Permit parking 7am-5pm $12, evenings $5", WED, 2, 12.0),
            ("Permit parking 7am-5pm $12, evenings $5", evening, 2, 5.0),
            # no price, a price for other hours, or permits other people hold
            ("$2/hr, permit parking 8am-5pm", WED, 2, "closed"), ("$2/hr, permit parking 8am-5pm", evening, 2, 4.0),
            ("Permit required 8am-5pm, $2/hr after 5pm", WED, 2, "closed"),
            ("Permit required 8am-5pm, $10 after 5pm", WED, 2, "closed"),
            ("Permit required 8am-6pm, $2/hr", WED, 2, "closed"),
            ("Permit holders only 8am-5pm $6", WED, 2, "closed"), ("Permit parking only 8am-5pm, $6", WED, 2, "closed")])

    def test_an_evening_price_after_a_day_price(self):
        """"7am-5pm $12, evenings $5": the day keeps its price."""
        evening = WED.replace(hour=19)
        self.check([(text, at, 2, want) for text in ("7am-5pm $12, evenings $5", "$12 7am-5pm; evening $5",
                                                     "7am-5pm $12, $5 evenings")
                    for at, want in ((WED, 12.0), (evening, 5.0))])

    def test_texts_near_a_closing_time_that_must_not_change(self):
        self.check([("$2/hr, no overnight parking", WED, 4, 8.0),
                    ("$2/hr, no overnight parking", WED.replace(hour=22), 8, "closed"),
                    ("$2/hr 8am-6pm", WED, 4, 8.0), ("$2/hr 8am-6pm", WED.replace(hour=19), 4, 0.0),
                    ("$2/hr Mon-Sat", SUN, 4, None), ("Enclosed garage, $2/hr 8am-6pm", WED, 4, 8.0),
                    ("$2/hr Mon-Sat 8am-6pm", SUN, 4, 0.0)])
        self.assertTrue(price("$2/hr, no parking fee after 6pm", WED.replace(hour=19), 2)[1])   # free then, not closed

    def test_a_free_city_lot_keeps_its_posted_closing_hours(self):
        layer = next(x for x in pk.cfg()["city_layers"] if x["id"] == "mississauga")
        rule = pk.layer_rule(layer, {"PaidOrFree": "Free", "MaxTime": "3 Hr Parking Maximum, (No Parking 3am-7am)"})[0]
        self.assertEqual(pk.price_rule(rule, WED, 120)[::2], (0.0, True))
        self.assertEqual(pk.price_rule(rule, WED.replace(hour=22), 480)[::2], (0.0, False))
        self.assertEqual(pk.layer_rule(layer, {"PaidOrFree": "Free"})[0], {"free": True})

    def test_a_maximum_for_each_day_group(self):
        at8, sat8 = WED.replace(hour=8), SAT.replace(hour=8)
        self.check([
            ("Mon-Fri $4/hr max $24; Sat-Sun $2/hr max $10", at8, 10, 24.0),
            ("Mon-Fri $4/hr max $24; Sat-Sun $2/hr max $10", sat8, 10, 10.0),
            ("$2/hr Mon-Fri, $10 max; $1/hr Sat-Sun, $5 max", at8, 9, 10.0),
            ("$2/hr Mon-Fri, $10 max; $1/hr Sat-Sun, $5 max", sat8, 9, 5.0),
            ("Weekdays $4/hr, $24 max; weekends $2/hr, $10 max", at8, 10, 24.0),
            ("Weekdays $4/hr, $24 max; weekends $2/hr, $10 max", sat8, 10, 10.0),
            # one maximum is shared, and a maximum beside its own hours stays there
            ("Mon-Fri $2/hr, Sat-Sun $1/hr, $10 max", at8, 9, 10.0),
            ("Mon-Fri $2/hr, Sat-Sun $1/hr, $5 max", sat8, 9, 5.0),
            ("Mon-Fri 8am-6pm $4/hr max $24; Sat-Sun 9am-5pm $2/hr max $10", at8, 10, 24.0),
            ("Mon-Fri 8am-6pm $4/hr max $24; Sat-Sun 9am-5pm $2/hr max $10", sat8, 10, 10.0)])

    def test_free_first_hours_on_some_days_only(self):
        self.check([
            ("$2/hr, first hour free on Sundays", WED, 2, 4.0), ("$2/hr, first hour free on Sundays", SUN, 2, 2.0),
            ("First hour free Sundays $2/hr", WED, 3, 6.0), ("First hour free Sundays $2/hr", SUN, 3, 4.0),
            ("$3/hr, first hour free Mon-Fri", SAT, 2, 6.0), ("$3/hr, first hour free Mon-Fri", SAT, 5, 15.0),
            ("$3/hr, first hour free Mon-Fri", WED, 2, 3.0), ("$3/hr, first hour free weekdays", SAT, 2, 6.0),
            ("$3/hr, first hour free weekdays", SAT, 1, 3.0), ("$3/hr, first hour free weekdays", WED, 1, 0.0),
            ("First 2 hours free on weekends, $3/hr", WED, 2, 6.0),
            ("First 2 hours free on weekends, $3/hr", SAT, 3, 3.0),
            ("$2/hr, Sundays first hour free", WED, 2, 4.0), ("$2/hr, Sundays first hour free", SUN, 2, 2.0),
            ("$2/hr Mon-Fri first hour free", WED, 2, 2.0), ("$2/hr Mon-Fri first hour free", SAT, 2, None),
            ("$2/hr, 2 hours free Sundays", WED, 3, 6.0), ("$2/hr, 2 hours free Sundays", SUN, 3, 2.0),
            # no days named, or a paid window with its own hours
            ("$2/hr, first hour free", SAT, 2, 2.0), ("First 2 hours free, $3/hr", WED, 3, 3.0),
            ("$2/hr Mon-Fri 8am-6pm, first hour free", WED, 2, 2.0),
            ("$2/hr Mon-Fri 8am-6pm, first hour free", SAT, 2, 0.0),
            ("$2/hr, free 24 hours on weekends", SAT, 2, 0.0)])

    def test_a_first_block_of_hours(self):
        tag = "First 2 Hours 3.30 CAD, then 1.70 CAD per half hour, up to a daily maximum of 14.75 CAD. Free on Sundays"
        self.check([
            (tag, WED, 1, 3.3), (tag, WED, 2, 3.3), (tag, WED, 2.5, 5.0), (tag, WED, 4, 10.1), (tag, WED, 10, 14.75),
            (tag, SUN, 4, 0.0), (tag, WED, 24, 29.5),
            ("$5 first 2 hours, $2 each additional hour", WED, 2, 5.0),
            ("$5 first 2 hours, $2 each additional hour", WED, 4, 9.0),
            ("$5 for the first 2 hours, then $2/hr", WED, 3, 7.0), ("First hour $5, then $3/hr", WED, 3, 11.0),
            ("First half hour $2, then $1.50 per half hour", WED, 1, 3.5),
            ("First 2 hours $5, then $2/hr, Mon-Fri 8am-6pm", WED.replace(hour=7), 4, 7.0),
            ("First 2 hours $5, then $2/hr, Mon-Fri 8am-6pm", WED.replace(hour=19), 4, 0.0),
            ("First hour $5, max $20", WED, 1, 5.0), ("First hour $5, max $20", WED, 4, 20.0),
            ("First 2 hours $3.30", WED, 2, 3.3), ("First 2 hours $3.30", WED, 4, None),
            # a price for half a day or more covers the first block too
            ("First hour $5, $25 per 24 hours", WED, 1, 5.0), ("First hour $5, $25 per 24 hours", WED, 2, 25.0),
            ("First hour $5, $25 per 24 hours", WED, 30, 50.0), ("First 2 hours $6, $20/24h", WED, 2, 6.0),
            ("First 2 hours $6, $20/24h", WED, 10, 20.0), ("First hour $5, $10 per 12 hours", WED, 3, 10.0),
            ("First hour $5, $10 per 12 hours", WED, 14, 20.0), ("First 2 hours $6, $3/hr, $20/24h", WED, 4, 12.0),
            ("First 2 hours $6, $3/hr, $20/24h", WED, 10, 20.0),
            # other first hours keep their meaning
            ("$5 first hour, $2 each additional hour", WED, 3, 9.0), ("$5 1st hour, $3/hr after", WED, 2, 8.0),
            ("First hour FREE. $1 per 1/2 hour. $9 Daily.", WED, 2, 2.0),
            ("First 15 min free, 5.50 CAD/30 min, 2.25 CAD/30 min subsequent, 12.25 CAD/day max", WED, 1, 11.0),
            ("2 hours free, then $3/hr", WED, 3, 3.0)])
        rule, _n = pk.parse_rate_text(tag)
        self.assertIn("$3.30 first 2 h, then $", pk.describe_rule(rule))
        rule, _notes = pk.parse_rate_text("First hour $5, $25 per 24 hours")
        self.assertEqual(pk.describe_rule(rule), "$5.00 first 1 h, $25.00 per 24 h")


def near(lat, lon, arrive, hours):
    """(find_parking result, warnings) from the bundled places only."""
    warnings = []
    return pk.find_parking(lat, lon, arrive, hours * 60, {"offline": True}, warnings), warnings


def place(lots):
    """find_parking sources replaced by hand-made lots: (name, metres north of DEST, rule, kind)."""
    def curated(lat, lon, arrive, stay_min, holidays, _radius, _warnings, party=None):
        return [pk.make_lot(n, lat + m / 111320.0, lon, kind, rule, "Town (curated)", "", "curated", (lat, lon),
                            arrive, stay_min, holidays) for n, m, rule, kind in lots], [], [], []
    return mock.patch.object(pk, "curated", side_effect=curated)


NIGHT_BAN = {"no_parking": [{"days": list(range(7)), "hours": ["02:00", "06:00"], "all_days": True}]}


class SearchOutput(unittest.TestCase):
    def test_no_lot_is_listed_twice(self):
        spots = [(p["id"], p["match"]["lat"], p["match"]["lon"]) for p in pk.load_places()]
        for name, lat, lon in spots + [("west of Blue Mountain Village", 44.5018, -80.3165)]:
            for at in (SAT, SAT_JUL):
                keys = [(o["name"], o["lat"], o["lon"]) for o in near(lat, lon, at, 5)[0]["options"]]
                self.assertEqual(len(keys), len(set(keys)), name)

    def test_free_lots_past_the_walk_are_named_once_and_still_offered(self):
        lots = [("Pay", 300, {"flat": 15.0}, "lot"), ("Resort free", 700, {"free": True}, "resort"),
                ("Town free", 750, {"free": True}, "lot")]
        with place(lots):
            res, warnings = near(DEST[0], DEST[1], WED, 4)
        self.assertEqual(sorted(o["name"] for o in res["options"]), ["Pay", "Resort free", "Town free"])
        self.assertTrue(all(o.get("beyond_walk") for o in res["options"] if o["name"] != "Pay"))
        saving = [w for w in warnings if w.startswith("free parking a longer walk away saves $15.00")]
        self.assertEqual([saving[0].count(n) for n in ("Resort free", "Town free")], [1, 1])

    def test_lots_that_do_not_fit_are_not_called_missing(self):
        # St. Jacobs village on a winter night, and Sauble Beach under its 2 h off-season limit
        for lat, lon, at, hours, why in ((43.537, -80.554, dt.datetime(2027, 1, 2, 22, 0), 12, "no parking"),
                                         (44.6318, -81.2720, SAT, 4, "max stay 2 h off season")):
            res, warnings = near(lat, lon, at, hours)
            self.assertTrue(any(o["cost"] == 0 and o["walk_m"] <= 800 and not o["fits_stay"] for o in res["options"]))
            text = [w for w in warnings if "widened" in w]
            self.assertEqual(len(text), 1, warnings)
            self.assertNotIn("no free or priced parking within", text[0])
            self.assertIn("does not fit your stay", text[0])
            self.assertIn(why, text[0])

    def test_what_the_wider_search_found(self):
        with place([("Near", 100, dict(NIGHT_BAN, hourly=2.0), "lot"), ("Far", 900, {"flat": 9.0}, "lot")]):
            res, w = near(DEST[0], DEST[1], WED.replace(hour=22), 8)
            self.assertEqual(res["options"][0]["name"], "Far")
            self.assertIn("Near: no parking 02:00 to 06:00 during your stay", w[0])
            self.assertNotIn("nothing", w[0])
            self.assertEqual(near(DEST[0], DEST[1], WED, 4)[1], [])       # fits by day: nothing to say
        with place([("Near", 100, dict(NIGHT_BAN, hourly=2.0), "lot"), ("Far", 900, dict(NIGHT_BAN, flat=9.0), "lot")]):
            self.assertIn("nothing with a known price there fits it either",
                          near(DEST[0], DEST[1], WED.replace(hour=22), 8)[1][0])
        with place([("Far", 900, {"flat": 9.0}, "lot")]):
            self.assertEqual(near(DEST[0], DEST[1], WED, 4)[1],
                             ["no free or priced parking within 800 m walk; widened the search to 1500 m"])


def data_lot(pid, start, arrive, hours):
    """The lot of a curated place whose name starts with `start`, priced for the stay."""
    p = next(x for x in pk.load_places() if x["id"] == pid)
    lots, _rules, _res, _src = pk.curated(p["match"]["lat"], p["match"]["lon"], arrive, hours * 60, set(), 6000, [])
    return next(x for x in lots if x["name"].startswith(start))


class PriceYear(unittest.TestCase):
    def test_every_priced_lot_says_the_year_of_its_price(self):
        for p in pk.load_places():
            for x in p["lots"]:
                r = x.get("rule")
                if r and not r.get("free"):
                    self.assertTrue(r.get("rate_year") or p.get("rate_year"), "%s / %s" % (p["id"], x["name"]))

    def test_last_years_price_is_marked_on_this_years_date(self):
        for pid, name in (("goderich", "Main Beach lot"), ("kingston-downtown", "Hanson"),
                          ("barrie-waterfront", "Centennial Beach")):
            x = data_lot(pid, name, SAT_JUL, 4)
            self.assertGreater(x["cost"], 0)
            self.assertIn("2026 rates; check the 2027 rates", x["notes"], name)
            self.assertEqual(pk.check_hint(x)["why"], "2026 price")
            self.assertNotIn("rates; check", data_lot(pid, name, SAT_JUL.replace(year=2026), 4)["notes"])

    def test_a_stated_end_date_replaces_the_calendar_year(self):
        parks = [("bronte-creek", "Bronte Creek"), ("sandbanks", "Outlet Beach"), ("sibbald-point", "Sibbald"),
                 ("pinery", "Day use P1"), ("algonquin-hwy60-west", "Whiskey"), ("algonquin-hwy60-east", "Lookout")]
        for pid, name in parks:
            for day, old in ((dt.datetime(2027, 2, 6, 10), False), (dt.datetime(2027, 3, 31, 10), False),
                             (dt.datetime(2027, 4, 1, 10), True)):
                x = data_lot(pid, name, day, 4)
                self.assertEqual(x["cost"], 21.0)
                self.assertEqual("check the 2027 rates" in x["notes"], old, (pid, day))
                self.assertEqual(pk.check_hint(x) is not None, old, (pid, day))
        # the town's lot listed with a provincial park keeps the town's own year
        beach = data_lot("wasaga-beach-provincial-park", "Dunkerron", dt.datetime(2027, 3, 20, 10), 4)
        self.assertIn("2026 rates; check the 2027 rates", beach["notes"])

    def test_no_advice_whose_date_is_over(self):
        gone = ("until Sep 30, 2026", "valid to 2026-12-31", "check before January", "proposed $17", "Oct 18, 2026",
                "Oct 31, 2026", "2026-07-17", "Nov 8, 2026")
        for p in pk.load_places():
            text = " ".join(list(p.get("rules") or []) + [x.get("notes") or "" for x in p["lots"]])
            for g in gone:
                self.assertNotIn(g, text, p["id"])


class PlaceRates(unittest.TestCase):
    def cost(self, *a):
        x = data_lot(*a)
        return x["cost"], x["fits_stay"]

    def test_grand_bend_night(self):
        night = dt.datetime(2027, 7, 10, 20, 0)
        for name, overnight, late, day in (("Municipal Dr", 10.0, 0.0, 0.0), ("Huron Ave", 18.0, 0.0, 35.0),
                                           ("Mid Town", 18.0, 0.0, 30.0)):
            self.assertEqual(self.cost("grand-bend", name, night, 13), (overnight, True))    # to 09:00
            self.assertEqual(self.cost("grand-bend", name, night, 7), (late, True))          # gone by 03:00
            self.assertEqual(self.cost("grand-bend", name, SAT_JUL, 6), (day, True))
            self.assertEqual(self.cost("grand-bend", name, SAT, 6), (0.0, True))             # winter day
            self.assertEqual(self.cost("grand-bend", name, SAT, 24), (10.0, True))           # winter night
        self.assertEqual(self.cost("grand-bend", "Municipal Dr", night, 37), (20.0, True))   # two nights

    def test_niagara_winter(self):
        for name in ("Niagara Parks Lot A", "Niagara Parks Lot B", "Queen Victoria Place"):
            x = data_lot("niagara-falls", name, WED, 5)
            self.assertEqual(x["cost"], 20.0, name)
            self.assertIn("$36", x["notes"])
            for month, want in ((2, 30.0), (7, 40.0), (10, 35.0), (11, 35.0), (12, 40.0)):
                self.assertEqual(data_lot("niagara-falls", name, dt.datetime(2027, month, 20, 10), 5)["cost"], want,
                                 (name, month))
        for name in ("City Lot 4", "City Lot 18", "City Lot 20"):
            x = data_lot("niagara-falls", name, WED, 5)
            self.assertIsNone(x["cost"], name)
            self.assertIn("price unknown", x["cost_text"])
            self.assertEqual(self.cost("niagara-falls", name, SAT_JUL, 5), (12.0, True))

    def test_blue_mountain_overflow_lot_is_paid(self):
        for at in (SAT, SAT_JUL):
            x = data_lot("blue-mountain-village", "P2A", at, 5)
            self.assertIsNone(x["cost"])
            self.assertIn("price unknown", x["cost_text"])
            self.assertIn("run by another company", x["notes"])
            self.assertEqual(self.cost("blue-mountain-village", "P2 ", at, 5), (15.0, True))
            self.assertEqual(self.cost("blue-mountain-village", "P3", at, 5), (0.0, True))
            _res, warnings = near(44.5018, -80.3165, at, 5)
            self.assertFalse([w for w in warnings if "free parking" in w and "P2A" in w])
        rules = next(p for p in pk.load_places() if p["id"] == "blue-mountain-village")["rules"]
        self.assertFalse([r for r in rules if r.startswith("Free resort lots") and "P2A" in r])

    def test_exhibition_place_2027(self):
        for at in (WED, WED.replace(hour=18)):       # no evening rate any more
            self.assertEqual([data_lot("ontario-place-exhibition", "Exhibition Place Lot %d" % n, at, 3)["cost"]
                              for n in (852, 853, 855, 856)], [20.0, 20.0, 17.0, 17.0])
        self.assertNotIn("check the 2027",
                         data_lot("ontario-place-exhibition", "Exhibition Place Lot 852", WED, 3)["notes"])

    def test_collingwood_2027(self):
        self.assertEqual(self.cost("collingwood", "Hurontario", WED, 2), (4.0, True))
        self.assertEqual(self.cost("collingwood", "Ste. Marie", WED, 4), (5.0, True))
        self.assertEqual(self.cost("collingwood", "Ste. Marie", SAT, 4), (0.0, True))

    def test_night_rules_are_said_on_the_lot(self):
        for name in ("Centennial Pool", "Charles Street", "Division Street", "Covert Street"):
            x = data_lot("cobourg", name, dt.datetime(2027, 1, 9, 20, 30), 3)
            self.assertIn("$10 overnight permit", x["notes"], name)
            self.assertEqual(x["cost"], 0.0)        # not added to the price: the town does not say how they combine
        x = data_lot("brockville", "Blockhouse Island", dt.datetime(2027, 1, 8, 19, 0), 14)
        self.assertEqual((x["cost"], x["fits_stay"]), (9.0, True))      # the winter ban is for streets
        self.assertIn("streets", x["notes"])


if __name__ == "__main__":
    unittest.main()
