"""Stops across the border from a trip that stays in Canada: a ride or a walk to them is no local one, so nobody is
sent there to board or get off, while a coach that passes through them, and trips that do cross, are planned as before.

Offline: the shipped Ontario file (its outlines and prices), synthetic feeds, every network call mocked.
Run: PYTHONPATH=tools/ci TRIP_PLANNER_NO_NETWORK=1 python -m unittest tests.test_border_stops -v
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_evening_trips as te  # noqa: E402   feed(), run(), depart(), warned(), from_stops()
from test_engine import th  # noqa: E402

ONTARIO = next(r for r in th.load_regions() if r["id"] == "ontario")
REGION = dict(ONTARIO, feeds=[], flat_fares=None)   # its outlines and prices, without its timetables
FORT_ERIE, UNION = (42.9106, -78.9200), (43.6453, -79.3806)
STOPS = {"Fort Erie": (42.9110, -78.9210), "Buffalo": (42.8837, -78.8720), "St. Catharines": (43.1786, -79.2453),
         "Union": (43.6450, -79.3800)}
FROM_BUFFALO = ("B", [("Buffalo", "08:10"), ("Union", "10:55")])
LOCAL = ("N", [("Fort Erie", "08:00"), ("St. Catharines", "09:00"), ("Union", "12:15")])

setUpModule, tearDownModule = te.setUpModule, te.tearDownModule


def run(buses, origin=FORT_ERIE, dest=UNION, stops=STOPS, when="07:00", countries=None, **kw):
    """countries: {latitude rounded to 1 decimal: code} the place lookup answers; without it the lookup fails."""
    def place(lat, lon, warnings):
        return {"names": set(), "country": (countries or {}).get(round(lat, 1)), "state": None}
    with mock.patch.object(th, "reverse_place_info", side_effect=place):
        return te.run(te.feed(stops, buses), origin, dest, *te.depart(when), "--max-hours", "8", "--all",
                      regions=[REGION], **kw)


def hubs(res):
    return {o["hub"] for o in res["pareto"] + res["others"] + res["all_options"]}


class StaysInCanada(unittest.TestCase):

    def test_no_hub_across_the_river(self):
        for countries in (None, {42.9: "CA", 43.6: "CA"}):   # the lookup failed, or it knows both ends
            with self.subTest(countries=countries):
                res = run([FROM_BUFFALO, LOCAL], countries=countries)
                self.assertNotIn("Buffalo", hubs(res))
                self.assertIn("St. Catharines", hubs(res))
                self.assertEqual(res["transit_only"]["legs"][0]["from"], "Fort Erie")
                w = te.warned(res, "across the border were left out")
                self.assertRegex(w, r"Buffalo \(4\.\d km from the origin\)")
                self.assertNotIn("St. Catharines", w)

    def test_no_last_ride_from_the_other_side(self):
        notl = (43.2553, -79.0717)
        stops = {"Union": STOPS["Union"], "Niagara Falls NY": (43.0846, -79.0633), "Niagara Falls": (43.1089, -79.0633)}
        coach = ("B", [("Union", "09:10"), ("Niagara Falls", "10:55"), ("Niagara Falls NY", "11:10")])
        res = run([coach], UNION, notl, stops, when="09:00")
        self.assertEqual(set(te.from_stops(res)), {"Niagara Falls"})
        self.assertEqual({p["name"] for p in res["finish_info"]["drop_points"]}, {"Niagara Falls"})
        self.assertIn("Niagara Falls NY (19.0 km from the destination)",
                      te.warned(res, "across the border were left out"))
        # only the New York stop is served: nothing is offered, rather than a ride over the bridge
        res = run([("B", [("Union", "09:10"), ("Niagara Falls NY", "11:10")])], UNION, notl, stops, when="09:00")
        self.assertEqual(te.from_stops(res), [])

    def test_no_walk_over_the_bridge(self):
        # Clifton Hill is 1.2 km from the New York stop in a straight line, inside the walk range
        stops = {"Union": STOPS["Union"], "Niagara Falls NY": (43.0846, -79.0633)}
        res = run([("B", [("Union", "09:10"), ("Niagara Falls NY", "11:10")])], UNION, (43.0915, -79.0745), stops,
                  when="09:00")
        self.assertIsNone(res["transit_only"])

    def test_a_coach_that_passes_through_still_counts(self):
        through = ("B", [("Fort Erie", "07:40"), ("Buffalo", "08:10"), ("Union", "10:55")])
        res = run([through])
        legs = [lg for lg in res["transit_only"]["legs"] if lg["type"] == "ride"]
        self.assertEqual([(lg["from"], lg["to"]) for lg in legs], [("Fort Erie", "Union")])
        self.assertNotIn("Buffalo", hubs(res))


class CrossesTheBorder(unittest.TestCase):
    """An end on the other side, or a place no region file holds: nothing is left out."""

    def test_a_trip_that_starts_or_ends_there(self):
        buffalo = (42.8850, -78.8730)
        for countries in (None, {42.9: "US", 43.6: "CA"}):
            with self.subTest(countries=countries):
                res = run([FROM_BUFFALO], buffalo, countries=countries)
                self.assertEqual(res["transit_only"]["legs"][0]["from"], "Buffalo")
                self.assertIsNone(te.warned(res, "were left out: Buffalo"))
        back = ("B", [("Union", "08:10"), ("Buffalo", "10:55")])
        res = run([back], UNION, buffalo)
        self.assertEqual(res["transit_only"]["legs"][0]["to"], "Buffalo")

    def test_a_change_of_coach_in_buffalo_on_the_way_to_new_york(self):
        stops = dict(STOPS, **{"New York": (40.7570, -73.9905)})
        buses = [("B", [("Union", "08:10"), ("Buffalo", "10:55")]), ("T", [("Buffalo", "11:30"), ("New York", "15:30")])]
        res = run(buses, UNION, (40.7572, -73.9900), stops, when="08:00")
        self.assertEqual([lg["to"] for lg in res["transit_only"]["legs"] if lg["type"] == "ride"],
                         ["Buffalo", "New York"])

    def test_another_country_s_files_have_no_say(self):
        us = dict(REGION, country="US")
        ends = (FORT_ERIE, UNION)
        self.assertEqual(len(th.other_side([REGION], REGION, ends, (None, None))), len(ONTARIO["across_border"]))
        self.assertEqual(th.other_side([REGION], us, ends, (None, None)), [])
        self.assertEqual(th.other_side([REGION], None, ends, (None, None)), [])
        self.assertEqual(th.other_side([REGION], REGION, ends, ("US", "CA")), [])


class Outlines(unittest.TestCase):
    """`across_border` in the Ontario file, against places on both banks."""
    US = {"Detroit Bus Station": (42.3278, -83.0584), "Detroit, Hart Plaza": (42.3283, -83.0440),
          "Port Huron station": (42.9603, -82.4440), "Port Huron, downtown": (42.9748, -82.4225),
          "Buffalo bus station": (42.8837, -78.8720), "Peace Bridge, US plaza": (42.9058, -78.8990),
          "Niagara Falls NY coach stop": (43.0846, -79.0633), "Niagara Falls NY station": (43.1097, -79.0549),
          "Goat Island": (43.0807, -79.0670), "Lewiston": (43.1728, -79.0460), "Fort Niagara": (43.2625, -79.0633),
          "Grand Island": (43.0200, -78.9620), "Rochester": (43.1566, -77.6088), "Erie": (42.1292, -80.0851)}
    CANADA = {"Windsor, coach terminal": (42.3152, -83.0419), "Windsor station": (42.3249, -83.0071),
              "Amherstburg": (42.1018, -83.1085), "Sarnia station": (42.9571, -82.3889),
              "Point Edward": (42.9960, -82.4160), "Fort Erie, Jarvis St": (42.9305, -78.9095),
              "Peace Bridge, Canadian plaza": (42.9052, -78.9160), "Niagara Falls bus terminal": (43.1085, -79.0636),
              "Table Rock": (43.0790, -79.0787), "Clifton Hill": (43.0915, -79.0745), "Queenston": (43.1660, -79.0560),
              "Niagara-on-the-Lake": (43.2553, -79.0717), "Navy Island": (43.0560, -79.0120),
              "Chippawa": (43.0640, -79.0480), "Port Colborne": (42.8867, -79.2510), "Port Dover": (42.7850, -80.2030),
              "Long Point": (42.5810, -80.3960), "Leamington": (42.0531, -82.5998), "Pelee Island": (41.7700, -82.6600),
              "Hamilton": (43.2557, -79.8711), "Toronto": (43.6453, -79.3806), "Kingston": (44.2312, -76.4810)}

    def test_places_on_both_banks(self):
        lands = [p["outline"] for p in ONTARIO["across_border"]]
        for places, want in ((self.US, 1), (self.CANADA, 0)):
            for name, pt in places.items():
                self.assertEqual(sum(th.in_outline(pt[0], pt[1], o) for o in lands), want, name)

    def test_each_outline_is_closed_by_the_code_and_names_its_source(self):
        for p in ONTARIO["across_border"]:
            self.assertNotEqual(p["outline"][0], p["outline"][-1], p["name"])
            self.assertIn("OpenStreetMap", p["outline_source"])
            self.assertTrue(p["name"])


if __name__ == "__main__":
    unittest.main()
