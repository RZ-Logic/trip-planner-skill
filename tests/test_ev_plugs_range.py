"""Regression tests for an electric car's plug, range and chargers: the port of a Tesla or of a 2026 IONIQ 5, a battery
and energy use that match the car's official range, 'Standard Range' names, engine sizes written 2.5i, a low starting
charge, chargers kept for guests or customers, and a destination without a charger.

Offline: every fetch is mocked. Run: python -m unittest tests.test_ev_plugs_range -v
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
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "plugins", "trip-planner", "skills", "trip-planner", "scripts"))
import ev_charging as ev  # noqa: E402
import vehicles as V  # noqa: E402
import test_ev as tev  # noqa: E402            at_km(), nst(), l2rec(), plan_st()
import test_drive_plan as tdp  # noqa: E402    Env, args_for, make_route, fake_retime
import test_car_profile as tcp  # noqa: E402   CarCase
import test_review_ev as trev  # noqa: E402    real_ev()
dp = tdp.dp
DEST = (45.2534, -81.6645)   # Tobermory


class RealCars(tcp.CarCase):
    """The real vehicles.py on the bundled index, charging planned by a stub that keeps the car profile it got."""

    def setUp(self):
        super().setUp()
        sys.modules["vehicles"] = V
        self.nodl = mock.patch.object(V, "_download_year", return_value=False)
        self.nodl.start()

    def tearDown(self):
        self.nodl.stop()
        super().tearDown()

    def car(self, query, *extra):
        self.evc.seen[:] = []
        args = (("--car", query) if query else ("--vehicle", "ev")) + extra
        res, text = self.run_plan(*args, ev=True)
        return self.evc.seen[0], res, text


def look(text):
    w = []
    with mock.patch.object(V, "_download_year", return_value=False):
        return V.lookup(text, w), w


def saying(warnings, *words):
    return [x for x in warnings if all(y in x for y in words)]


# --------------------------------------------------------------------------- the plug

class TeslaPlug(RealCars):
    def test_model_s_and_x_use_superchargers(self):
        st = tev.nst(10, code="TESLA", net="Tesla", name="Tesla Supercharger")
        for q in ("2023 Tesla Model S", "2022 Tesla Model X", "2024 Tesla Cybertruck"):
            with self.subTest(car=q):
                e, res, _ = self.car(q)
                self.assertEqual((e["key"], e["port"], e["connectors"], e["tesla"]),
                                 ("generic", "NACS", {"TESLA"}, True))
                self.assertTrue(ev.compatible(st, e))
                self.assertIsNone(ev.compatible(tev.nst(10), e))   # a CCS-only site
                self.assertFalse(saying(res["warnings"], "CCS"), res["warnings"])

    def test_adapter_adds_ccs(self):
        e, _, _ = self.car("2023 Tesla Model S", "--nacs-adapter")
        self.assertEqual(e["connectors"], {"TESLA", "J1772COMBO"})

    def test_own_figures_keep_the_plug(self):
        e, _, _ = self.car("2023 Tesla Model S", "--kwh-per-100km", "19", "--battery-kwh", "95", "--max-dc-kw", "250")
        self.assertEqual((e["port"], e["battery_kwh"]), ("NACS", 95.0))

    def test_other_cars_name_the_plug_assumed(self):
        for extra in ((), ("--battery-kwh", "75", "--max-dc-kw", "155")):
            with self.subTest(extra=extra):
                e, res, _ = self.car("2023 Polestar 2", *extra)
                self.assertEqual(e["connectors"], {"J1772COMBO"})
                self.assertTrue(saying(res["warnings"], "assumes 2023 Polestar 2 has a CCS", "NACS", "check the plugs"),
                                res["warnings"])

    def test_the_generic_car_line_names_the_plug(self):
        _, _, text = self.car(None)
        self.assertIn("CCS plug", self.car_line(text)[0])


class PortByYear(RealCars):
    def test_2026_cars_have_nacs(self):
        for q in ("2026 Hyundai IONIQ 5", "2026 Kia EV9", "2026 Hyundai IONIQ 9"):
            with self.subTest(car=q):
                e, res, _ = self.car(q)
                self.assertEqual((e["port"], e["connectors"], e["tesla"]), ("NACS", {"TESLA"}, False))
                self.assertTrue(saying(res["warnings"], "NACS", "--nacs-adapter"), res["warnings"])
                e, res, _ = self.car(q, "--nacs-adapter")
                self.assertEqual(e["connectors"], {"TESLA", "J1772COMBO"})
                self.assertFalse(saying(res["warnings"], "leaves out CCS"), res["warnings"])

    def test_superchargers_price_them_as_visitors(self):
        # a NACS Hyundai is no Tesla: the non-Tesla price, and only sites open to other makes
        e, _, _ = self.car("2026 Hyundai IONIQ 5")
        st = dict(tev.nst(10, code="TESLA", net="Tesla", name="X - Tesla Supercharger"),
                  access_text="24 hours daily. Open to Teslas only.")
        self.assertIsNone(ev.compatible(st, e))

    def test_guard_earlier_years_keep_ccs(self):
        for q in ("2025 Hyundai IONIQ 5", "2025 Kia EV9", "2024 Kia EV6"):
            with self.subTest(car=q):
                self.assertEqual(self.car(q)[0]["connectors"], {"J1772COMBO"})

    def test_without_a_year_the_plan_says_which_port(self):
        e, res, _ = self.car("Hyundai IONIQ 5")
        self.assertEqual(e["port"], "NACS")
        self.assertTrue(saying(res["warnings"], "no model year given", "2022 to 2025", "CCS"), res["warnings"])
        e, res, _ = self.car(None, "--ev-model", "ioniq5")
        self.assertEqual(e["port"], "CCS1")
        self.assertTrue(saying(res["warnings"], "from model year 2026", "NACS"), res["warnings"])


# --------------------------------------------------------------------------- battery and energy

class OfficialRange(RealCars):
    def full_range_km(self, e):
        """Distance a full battery drives at the rating: 55% highway and 45% city is NRCan's own mix."""
        comb = 0.45 * e["kwh_100km_city"] + 0.55 * e["kwh_100km_hwy"]
        return e["battery_kwh"] / (comb * e["usable_ratio"] / 100.0)

    def test_big_and_small_batteries_from_the_range(self):
        for q, lo, hi in (("2024 Chevrolet Silverado EV 4WT", 195, 220), ("2023 Tesla Model S", 90, 105),
                          ("2026 Hyundai IONIQ 9 RWD", 100, 115), ("2020 Hyundai Ioniq Electric", 30, 45)):
            with self.subTest(car=q):
                e, res, _ = self.car(q)
                self.assertEqual(e["key"], "generic")
                self.assertTrue(lo <= e["battery_kwh"] <= hi, e["battery_kwh"])
                self.assertTrue(saying(res["warnings"], "imply about %.0f kWh" % e["battery_kwh"]), res["warnings"])

    def test_guard_a_battery_you_give_wins(self):
        self.assertEqual(self.car("2024 Chevrolet Silverado EV 4WT", "--battery-kwh", "150")[0]["battery_kwh"], 150.0)

    def test_a_full_battery_drives_the_official_range(self):
        for q, km in (("2024 Chevrolet Silverado EV 4WT", 724), ("2023 Tesla Model 3 RWD", 438),
                      ("2025 Chevrolet Equinox EV AWD", 459), ("2022 Nissan LEAF Plus", 349)):
            with self.subTest(car=q):
                e, res, _ = self.car(q)
                self.assertAlmostEqual(self.full_range_km(e), res["car"]["range_km"], delta=0.02 * km)
                self.assertAlmostEqual(res["car"]["range_km"], km, delta=0.02 * km)

    def test_every_preset_drives_its_official_range(self):
        for key, p in ev._ev()["cars"].items():
            if p.get("nrcan_ref"):
                with self.subTest(preset=key):
                    e = ev.car_profile(key)
                    km = e["battery_kwh"] / (p["nrcan_ref"]["kwh_100km"] * e["usable_ratio"] / 100.0)
                    self.assertAlmostEqual(km, p["nrcan_ref"]["range_km"], delta=1)


class EnergyOfThePlan(unittest.TestCase):
    """One 200 km trip at 20 C without a stop: what the battery gives, and what the energy costs at home."""

    def go(self, car, km=200, soc=0.9, **opts):
        return tev.plan_st([], km, car, soc, temp=20.0, near=[], **opts)[0]

    def test_the_battery_gives_less_than_the_plug_took(self):
        car = ev.car_profile("equinox")
        r = self.go(car)
        self.assertLess(0.9 - r["arrive_soc"], r["kwh_100km"] * 2 / car["battery_kwh"] - 0.05)
        ref = ev._ev()["cars"]["equinox"]["nrcan_ref"]
        want = r["kwh_100km"] * 200 / (ref["range_km"] * ref["kwh_100km"])
        self.assertAlmostEqual(0.9 - r["arrive_soc"], want, delta=0.002)

    def test_guard_home_cost_keeps_the_energy_at_the_plug(self):
        r = self.go(ev.car_profile("equinox"), home_rate=0.10)
        self.assertAlmostEqual(r["home_energy_cost"], r["kwh_100km"] * 2 * 0.10, delta=0.02)

    def test_guard_your_own_figure_is_what_the_battery_gives(self):
        r = self.go(ev.car_profile("equinox", kwh_per_100km=20))
        self.assertAlmostEqual(0.9 - r["arrive_soc"], r["kwh_100km"] * 2 / 85.0, delta=0.002)

    def test_public_energy_is_not_billed_again_at_home(self):
        car = ev.car_profile("equinox")
        r = tev.plan_st([tev.nst(200)], 420, car, 0.8, temp=10.0, near=[], home_rate=0.10)[0]
        public = sum(s["kwh"] for s in r["stops"])
        self.assertGreater(public, 10)
        self.assertAlmostEqual(r["home_energy_cost"], 0.10 * (r["kwh_used"] - public / car["usable_ratio"]), delta=0.02)


# --------------------------------------------------------------------------- names

class StandardRange(unittest.TestCase):
    def test_tesla_standard_range_is_the_rwd_car(self):
        for q, km in (("2023 Tesla Model Y Standard Range", 394), ("2023 Tesla Model Y SR", 394),
                      ("2023 Tesla Model 3 standard range plus", 438), ("2024 Tesla Model Y Std Range", 386)):
            with self.subTest(car=q):
                got, w = look(q)
                self.assertEqual(got["range_km"], km)
                self.assertTrue(got["label"].endswith("RWD"), got["label"])
                self.assertTrue(saying(w, "no 202", "Standard Range", "rear-wheel-drive"), w)

    def test_short_and_full_words_are_the_same(self):
        for q, km in (("2025 Chevrolet Silverado EV Standard Range", 454),
                      ("2025 Chevrolet Silverado EV WT Std Range", 454),
                      ("2025 Chevrolet Silverado EV Extended Range", 657),
                      ("2025 Chevrolet Silverado EV Ext Range", 657),
                      ("2022 Ford F-150 Lightning ER", 515), ("2023 Hyundai IONIQ 5 SR", 354)):
            with self.subTest(car=q):
                got, w = look(q)
                self.assertEqual(got["range_km"], km)
                self.assertFalse(saying(w, "ignored"), w)

    def test_no_such_version_is_a_rough_match_on_the_shortest(self):
        got, w = look("2024 Hyundai IONIQ 5 Standard Range")
        self.assertEqual((got["range_km"], got["confidence"]), (410, "low"))
        self.assertIn("2024 Hyundai IONIQ 5 Long Range", got["alternatives"])
        self.assertTrue(saying(w, "no 2024 Hyundai IONIQ 5 Standard Range", "--battery-kwh"), w)
        got, w = look("2024 Hyundai IONIQ 6 Standard Range")   # four versions, 435 to 581 km
        self.assertEqual((got["range_km"], got["confidence"]), (435, "low"))

    def test_guard_long_range_and_gas_trims(self):
        got, _ = look("2023 Tesla Model Y Long Range")
        self.assertTrue(all("Long Range" in n for n in got["variant_names"]), got["variant_names"])
        got, _ = look("2022 Toyota Tacoma SR")
        self.assertEqual(got["kind"], "gas")


class OneCarNotAnAverage(unittest.TestCase):
    def test_two_standard_range_cars_are_not_averaged(self):
        for year, plus in ((2021, 423), (2020, 402)):
            with self.subTest(year=year):
                got, w = look("%d Tesla Model 3 Standard Range" % year)
                self.assertEqual((got["range_km"], got["confidence"]), (151, "low"))
                self.assertIn("%d Tesla Model 3 Standard Range Plus" % year, got["alternatives"])
                self.assertTrue(saying(w, "151 to %d km" % plus), w)
                for name in ("Standard Range Plus", "SR+"):
                    got, _ = look("%d Tesla Model 3 %s" % (year, name))
                    self.assertEqual((got["range_km"], got["confidence"]), (plus, "high"))

    def test_every_figure_is_one_listed_car(self):
        rows = [r for r in V._search()["rows"] if r.kind == "e"]
        for q in ("2020 Nissan LEAF", "2023 Hyundai IONIQ 6", "2022 Kia EV6 Long Range AWD", "2024 Tesla Model Y",
                  "2025 Ford Mustang Mach-E AWD", "2020 Kia Soul electric"):
            with self.subTest(car=q):
                got, _ = look(q)
                self.assertTrue([r for r in rows if r.year == got["year"] and r.model in got["variant_names"] and
                                 (r.range_km, r.city, r.hwy, r.comb) ==
                                 (got["range_km"], got["city"], got["hwy"], got["comb"])], got)


class EngineSuffix(unittest.TestCase):
    def test_suffixes_after_the_engine_size(self):
        for q, litres in (("2018 Subaru Impreza 2.0i", 2.0), ("2016 Subaru Outback 2.5i", 2.5),
                          ("2016 Subaru Outback 3.6R", 3.6), ("2018 Subaru Forester 2.0XT", 2.0),
                          ("2012 Nissan Altima 2.5S", 2.5), ("2012 Nissan Altima 3.5SR", 3.5),
                          ("2015 Mazda 3 2.5s", 2.5)):
            with self.subTest(car=q):
                got, w = look(q)
                self.assertIsNotNone(got, w)
                self.assertEqual(got["engines"], [litres])
                plain = look(re.sub(r"(\d\.\d)\w+$", r"\1", q))[0]
                self.assertEqual(got["comb"], plain["comb"])

    def test_guard_model_designators_are_still_refused(self):
        got, w = look("2022 Lexus UX 300e")
        self.assertIsNone(got)
        self.assertTrue(saying(w, "300e"), w)
        self.assertEqual(look("2020 Lexus RX 450h")[0]["kind"], "hybrid")

    def test_guard_old_ratings_that_name_the_trim(self):
        got, _ = look("2010 Subaru Impreza 2.5i")
        self.assertTrue(all("2.5i" in n for n in got["variant_names"]), got["variant_names"])


# --------------------------------------------------------------------------- a low start

class LowStart(unittest.TestCase):
    CAR = ev.car_profile("equinox")

    def go(self, soc, km, ports=4, route=300):
        return tev.plan_st([tev.nst(km, ports=ports), tev.nst(150)], route, self.CAR, soc, temp=15.0, near=[])

    def test_a_charger_near_by_is_used_from_just_above_the_reserve(self):
        r, w = self.go(0.20, 30)
        self.assertTrue(r["feasible"], w)
        s = r["stops"][0]
        self.assertEqual(s["km_along"], 30.0)
        self.assertTrue(0.05 <= s["arrive_soc"] < 0.15, s["arrive_soc"])
        self.assertIn(r["low_start_note"], r["notes"])
        got = re.search(r"\(km 30\): you reach it at (\d+)%, below the 15% reserve", r["low_start_note"])
        self.assertAlmostEqual(int(got.group(1)), s["arrive_soc"] * 100, delta=0.6)

    def test_below_the_reserve_the_note_gives_the_arrival(self):
        r, _ = self.go(0.14, 10)
        self.assertTrue(r["feasible"])
        self.assertIn("you reach it at %.0f%%" % (r["stops"][0]["arrive_soc"] * 100), r["low_start_note"])

    def test_no_such_stop_from_a_higher_start(self):
        # more than 10 points above the reserve: a first charger reached below it is refused, with the charge left
        r, w = tev.plan_st([tev.nst(200)], 400, self.CAR, 0.50, near=[])
        self.assertFalse(r["feasible"])
        self.assertFalse(r.get("low_start_note"))
        self.assertTrue(saying(w, "next one at km 200", "arrive with about"), w)

    def test_guard_never_out_of_charge(self):
        r, _ = tev.plan_st([tev.nst(120)], 300, self.CAR, 0.20, near=[])
        self.assertFalse(r["feasible"])

    def test_a_single_port_first_stop_asks_to_check(self):
        r, w = self.go(0.20, 5, ports=1)
        self.assertTrue(r["feasible"], w)
        self.assertGreaterEqual(r["stops"][0]["arrive_soc"], 0.15)
        self.assertIn("only one port", r["low_start_note"])


# --------------------------------------------------------------------------- who may charge there

def hotel(sid, name, access, off=0.0, pricing="Free"):
    return dict(tev.l2rec(sid, name, DEST[0] + off, DEST[1], pricing=pricing), access_days_time=access)


class GuestChargers(unittest.TestCase):
    CAR = ev.car_profile("equinox")
    LIMITED = ("24 hours daily; for guests only", "24 hours daily; for guest use only", "for clients",
               "for employee use only",
               "7am-10pm; for customer use only", "GMC/ford vehicles only",
               "Dealership business hours; for customers only", "Not open to the public", "24 hours daily; guest use",
               "24 hours daily; not for public use", "Visitors only", "Hotel guests", "Restricted to employees",
               "Must be a registered guest", "Only available to residents", "Members only", "private use only",
               "Staff and permit holders only", "Guests only, $10 per session", "24 hours daily; for student use",
               "Employees only Mon-Fri 8am-5pm", "24 hours daily; for Nissan vehicles only",
               "for patients, and their visitors only", "for customers and/or guests",
               "staff, students and visitors only")
    OPEN = ("24 hours daily", "", "primarily for client use", "staff have priority", "$25 flat rate",
            "for guest use only or with parking fee", "Mon: 9:00am-5:00pm; Tue: 9:00am-5:00pm",
            "for customer use only; available for non-customer use with permission", "Dealership business hours",
            "24 hours daily; for electric vehicles only", "electric vehicles only", "plug-in vehicles only",
            "spots reserved for electric vehicles", "Level 2 only for vehicles under 3 m",
            "must be a ChargePoint member", "24 hours daily; FLO members only discount",
            "customers can pay by app only", "Dealership business hours only", "Service centre, eastbound only",
            "available to the general public; for staff and residents", "for customers and the public",
            "Not open to the public after 11pm", "free for customers only", "for visitors and customers")

    def test_on_the_way(self):
        for text in self.LIMITED:
            with self.subTest(access=text):
                sts = [dict(tev.nst(150, name="Dealer", kw=180.0), access_text=text),
                       tev.nst(145, name="Plaza", kw=100.0)]
                r, w = tev.plan_st(sts, 420, self.CAR, 0.8, near=[])
                self.assertEqual([s["name"] for s in r["stops"]][:1], ["Plaza"], w)

    def test_a_long_text_does_not_stop_the_plan(self):
        """In another process: a pattern that tries every way to split the text would never finish."""
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import ev_charging as ev\n"
                "print([ev.limited_access({'access_text': s * 400 + 'x'}) for s in %r])"
                % (["guests and ", "for guests, ", "or private", "a guests, and ", "for staff & ", "not for ",
                    "ford and ", "member of flo ", "only for a b "],))
        out = subprocess.run([sys.executable, "-c", code, os.path.dirname(ev.__file__)], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=60)
        self.assertEqual((out.returncode, out.stderr), (0, b""))

    def test_guard_open_ones_stay(self):
        for text in self.OPEN:
            with self.subTest(access=text):
                self.assertTrue(ev.compatible(dict(tev.nst(150), access_text=text), self.CAR))

    def test_one_make_only(self):
        for text, model, ok in (("Ford vehicles only", "mach-e", True), ("Ford vehicles only", "equinox", False),
                                ("for GM vehicles only", "equinox", True), ("Tesla vehicles only", "model-y", True)):
            with self.subTest(access=text, car=model):
                car = ev.car_profile(model, nacs_adapter=True)
                self.assertEqual(bool(ev.compatible(dict(tev.nst(150), access_text=text), car)), ok)

    def test_the_words_shown(self):
        for text, want in (("Not open to the public after 11pm", "Not open to the public after 11pm"),
                           ("24 hours daily; Open to the public", ""),
                           ("24 hours daily; pay by app only", "pay by app only")):
            self.assertEqual(ev.access_note({"access_text": text}), want)

    def near(self, recs):
        with mock.patch.object(ev, "stations_near", return_value=[ev.norm_nlr(r) for r in recs]):
            return ev._dest_chargers(DEST, self.CAR, [], {})

    def test_near_the_destination(self):
        rows = self.near([hotel(1, "Escarpment Heights Motel", "24 hours daily; for guests only", 0.001),
                          hotel(2, "Grandview Motel", "24 hours daily; for guests only", 0.002),
                          hotel(3, "Tobermory Princess Hotel", "24 hours daily", 0.0025, "$25 flat rate")])
        self.assertEqual([x["name"] for x in rows], ["Tobermory Princess Hotel"])

    def test_a_guest_post_beside_an_open_one(self):
        # two records on one spot: the open one is listed under its own name, with its own ports
        rows = self.near([hotel(1, "Blue Bay Motel", "24 hours daily; for guests only", 0.0025),
                          hotel(2, "Tobermory Princess Hotel", "24 hours daily", 0.0025)])
        self.assertEqual([(x["name"], x["ports"]) for x in rows], [("Tobermory Princess Hotel", 2)])

    def test_hours_are_shown(self):
        week = "; ".join("%s: 9:00am-5:00pm" % d for d in ("Mon", "Tue", "Wed", "Thu", "Fri"))
        rows = self.near([hotel(1, "Town hall", week, 0.001)])
        self.assertEqual(rows[0]["access"], "Mon-Fri 9:00am-5:00pm")
        r, _ = tev.plan_st([dict(tev.nst(150), access_text="6am-11pm daily")], 420, self.CAR, 0.8, near=[])
        self.assertEqual(r["stops"][0]["access"], "6am-11pm daily")
        r, _ = tev.plan_st([dict(tev.nst(150), access_text="24 hours daily")], 420, self.CAR, 0.8, near=[])
        self.assertEqual(r["stops"][0]["access"], "")

    def test_openstreetmap_access(self):
        e = {"type": "node", "id": 1, "lat": 44.0, "lon": -79.0,
             "tags": {"amenity": "charging_station", "socket:type1_combo": "2", "socket:type1_combo:output": "100 kW"}}
        self.assertTrue(ev.compatible(ev.norm_osm(e), self.CAR))
        for who in ("customers", "private", "no", "employees", "residents", "permit"):
            e["tags"]["access"] = who
            self.assertIsNone(ev.compatible(ev.norm_osm(e), self.CAR), who)


# --------------------------------------------------------------------------- nothing listed at the destination

class NoChargerAtTheDestination(unittest.TestCase):
    CAR = ev.car_profile("equinox")

    def trip(self, km, near, stations=(), soc=0.9):
        r, _ = tev.plan_st(list(stations), km, self.CAR, soc, temp=-5.0, near=near, return_trip=True)
        return r, [n for n in r["notes"] if n.startswith("Return trip")][0]

    def test_no_level_2_time_for_a_charger_that_is_not_there(self):
        for near, why in (([], "no public charger is listed within 5 mi"), (None, "was unavailable")):
            with self.subTest(near=near):
                r, note = self.trip(150, near)
                self.assertNotIn("Level 2", note)
                self.assertIn(why, note)
                self.assertIn("fast charger on the way back", note)

    def test_nor_when_the_drive_back_needs_more_than_one_charge(self):
        sts = [tev.nst(k) for k in (100, 200, 300)]
        for near in ([], None):
            with self.subTest(near=near):
                r, note = self.trip(400, near, sts)
                self.assertNotRegex(note, r"\d h on a")
                self.assertTrue(r["return_plan"]["feasible"])
                self.assertIn("check PlugShare", note)
                r, note = self.trip(400, near)   # and when no plan back was found at all
                self.assertFalse(r["return_plan"]["feasible"])
                self.assertNotIn("charge at the destination", note)
                self.assertIn("find a plug where you stay", note)

    def test_guard_a_listed_charger_gives_its_time(self):
        lat, lon = tev.at_km(150)
        r, note = self.trip(150, [ev.norm_nlr(tev.l2rec(9, "Library", lat, lon))])
        self.assertRegex(note, r"at the destination, about \d+\.\d h on a 7(\.2)? kW Level 2")

    def test_a_fast_charger_alone_gives_no_level_2_time(self):
        lat, lon = tev.at_km(150)
        st = dict(tev.nst(150, name="Plaza DC"), lat=lat, lon=lon)
        _, note = self.trip(150, [st])
        self.assertNotIn("Level 2", note)
        self.assertIn("150 kW DC at Plaza DC", note)

    def test_level_2_hours_count_the_loss_once(self):
        lat, lon = tev.at_km(150)
        r, note = self.trip(150, [ev.norm_nlr(tev.l2rec(9, "Library", lat, lon))])
        kwh = float(re.search(r"\((\d+) kWh\)", note).group(1))
        hours = float(re.search(r"about ([\d.]+) h", note).group(1))
        self.assertAlmostEqual(hours, kwh / (7.2 * 0.9), delta=0.11)
        # the top-up is battery energy: the rated use of both ways less the charge the trip starts with
        ratio = self.CAR["usable_ratio"]
        need = 2 * r["kwh_100km"] * 1.5 * ratio - (0.9 - r["reserve"]) * 85.0
        self.assertAlmostEqual(kwh, need, delta=1.0)

    def test_the_plan_says_when_the_way_back_was_not_searched(self):
        r, _ = self.trip(150, [])
        self.assertTrue(r["back_unsearched"])
        o, d = (43.65, -79.38), (45.42, -75.69)

        def get_routes(o_, d_, depart, opts, warnings, arrive_at=None):
            return [tdp.fake_retime(tdp.make_route("fastest", o, d, 150.0, 6000), depart, opts)]
        for fracs, listed, priced in (((), False, True), ((0.5,), True, True), ((0.5,), True, False)):
            with self.subTest(chargers=fracs, priced=priced), tdp.Env(), \
                    mock.patch.dict(sys.modules, {"ev_charging": trev.real_ev(lambda km: list(fracs))}):
                sys.modules["drive_route"].get_routes = get_routes
                if not priced:
                    sys.modules["drive_route"].reverse_for_return = mock.Mock(side_effect=ValueError("no route back"))
                res = dp.plan(tdp.args_for(
                    "--origin", "%f,%f" % o, "--dest", "%f,%f" % d, "--weather", "clear", "--temp-c", "-5",
                    "--incidents", "off", "--depart", "2026-10-16 08:00", "--vehicle", "ev", "--ev-model", "equinox",
                    "--soc", "90", "--park-and-ride", "off", "--round-trip", "--stay-hours", "3", "--transponder"))
                text = dp.render(res)
                if not priced:
                    self.assertIn("no charger on the way back was looked up: find one in PlugShare", text)
                elif listed:
                    self.assertNotIn("no charger on the way back was looked up", text)
                    self.assertTrue(res["charging_return"]["stops"], text)
                else:   # no charger anywhere: never told to charge at a destination that lists none
                    self.assertNotIn("; charge at the destination", text)
                    self.assertIn("find a charger near the destination first", text)


class ChargingLines(unittest.TestCase):
    """What the CHARGING section prints."""

    def test_access_and_low_start(self):
        o, d = (43.65, -79.38), (45.42, -75.69)

        def get_routes(o_, d_, depart, opts, warnings, arrive_at=None):
            return [tdp.fake_retime(tdp.make_route("fastest", o, d, 300.0, 4 * 3600), depart, opts)]
        real = trev.st_at

        def st_at(*a, **kw):
            return dict(real(*a, **kw), access_text="6am-11pm daily")
        with tdp.Env(), mock.patch.object(trev, "st_at", st_at), \
                mock.patch.dict(sys.modules, {"ev_charging": trev.real_ev(lambda km: [0.1, 0.5, 0.8])}):
            sys.modules["drive_route"].get_routes = get_routes
            text = dp.render(dp.plan(tdp.args_for(
                "--origin", "%f,%f" % o, "--dest", "%f,%f" % d, "--weather", "clear", "--temp-c", "15",
                "--incidents", "off", "--depart", "2026-10-16 08:00", "--vehicle", "ev", "--ev-model", "equinox",
                "--soc", "20", "--park-and-ride", "off")))
        self.assertIn("listed access: 6am-11pm daily", text)
        self.assertRegex(text, r"you reach it at \d+%, below the 15% reserve")


if __name__ == "__main__":
    unittest.main()
