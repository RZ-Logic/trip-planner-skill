#!/usr/bin/env python3
"""Record the planner's answers for the demo page (demo/index.html).

    python demo/record.py 2027-01-12

Runs plan() of trip_hubs.py once for each departure time of one evening and writes demo/data.js. The page works out
no trip of its own: every place to get out of the car, its price, its arrival and the vehicles after it are what the
planner returned. The one addition is the path of each bus and train, read from the same timetables so that the map can
draw it.

Pick a day that every agency's timetable covers, and not today, because the planner leaves out rides it is too late to
book. This stops when the planner warns of anything the page has no way to show: a timetable that has ended, a router
that did not answer, a stop without a full fare.

Python 3.8+, standard library only. It needs the network: the agencies' timetables (the planner keeps them for three
days) and one distance request for every 200 places, asked once and used for all departures.
"""
import contextlib
import datetime as dt
import io
import json
import math
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "plugins" / "trip-planner" / "skills" / "trip-planner" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import trip_hubs as planner  # noqa: E402

START = ("Milton Community Park", 43.498757, -79.855987)
END = ("Square One", 43.5933, -79.6441)
TIMES = ("20:00", "20:30", "21:00", "21:30", "22:00", "22:30", "23:00", "23:30")

# ---------------------------------------------------------------- the map
# Turned 51 degrees, so that the streets of Milton and Mississauga run level and upright, the trip reads from left to
# right and the lake is at the bottom. North is to the upper right. The lake and the highways in index.html were drawn
# with the same numbers.
TURN = math.radians(51)
LEFT, TOP, UNITS_PER_KM = -11.9, 6.7, 305
WIDTH, HEIGHT = 10000, 6650


def on_map(lat, lon):
    east = (lon - START[2]) * 111.320 * math.cos(math.radians(43.5))
    north = (lat - START[1]) * 110.574
    along = east * math.cos(TURN) + north * math.sin(TURN)
    up = north * math.cos(TURN) - east * math.sin(TURN)
    return round((along - LEFT) * UNITS_PER_KM), round((TOP - up) * UNITS_PER_KM)


def simplify(points, keep, tolerance=18):
    """Indexes of the points worth drawing: those in `keep`, and the bends between them (Douglas-Peucker, in map
    units; 18 is about 60 m)."""
    def bends(a, b):
        (ax, ay), (bx, by) = points[a], points[b]
        span = math.hypot(bx - ax, by - ay)
        far, at = tolerance, None
        for i in range(a + 1, b):
            px, py = points[i]
            t = 0 if not span else max(0, min(1, ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / span ** 2))
            off = math.hypot(px - ax - t * (bx - ax), py - ay - t * (by - ay))
            if off > far:
                far, at = off, i
        return bends(a, at) + [at] + bends(at, b) if at else []

    fixed = sorted(keep)
    out = fixed[:1]
    for a, b in zip(fixed, fixed[1:]):
        out += bends(a, b) + [b]
    return out


# ---------------------------------------------------------------- running the planner
# The planner's warnings that the page has a place for: stops left off the list, and hours when transit alone does not
# get there
SHOWN = (" hubs hidden because ", "Transit only does not work at this hour", "no departures between ")


def ask_once(table):
    """The planner's distance request, answered from memory for stops an earlier departure already asked about."""
    known = {}

    def asked(base, origin, points, to_origin=False):
        key = [(tuple(origin), tuple(p), to_origin) for p in points]
        new = [i for i, k in enumerate(key) if k not in known]
        if new:
            for i, answer in zip(new, table(base, origin, [points[i] for i in new], to_origin)):
                known[key[i]] = answer
        return [known[k] for k in key]
    return asked


def run(day, time, networks):
    """One departure: the planner's result and the timetables it searched."""
    args = planner.build_parser().parse_args([
        "--origin", "%f,%f" % START[1:], "--dest", "%f,%f" % END[1:], "--depart", "%s %s" % (day, time), "--all"])
    with contextlib.redirect_stderr(io.StringIO()):
        result = planner.plan(args)
    return result, networks[-1]


def vehicle_stops(network, wanted):
    """{trip: [(stop, arrival, departure)]} for the trips in `wanted`, in the order the vehicle makes them."""
    hops = {}
    for hop in network.conns:
        if hop[4] in wanted:
            hops.setdefault(hop[4], []).append(hop)
    stops = {}
    for trip, rows in hops.items():
        rows.sort(key=lambda h: (h[0], h[7]))
        stops[trip] = ([(rows[0][2], None, rows[0][0])]
                       + [(a[3], a[1], b[0]) for a, b in zip(rows, rows[1:])] + [(rows[-1][3], rows[-1][1], None)])
    return stops


# ---------------------------------------------------------------- what the page needs of it
class Table(list):
    """A list without repeats: add() returns the item's index."""
    def __init__(self):
        super().__init__()
        self.index = {}

    def add(self, item):
        if item not in self.index:
            self.index[item] = len(self)
            self.append(item)
        return self.index[item]


def tidy(name):
    """A stop name as a person would write it: 'DERRY RD @ NINTH LINE' -> 'Derry Rd at Ninth Line'."""
    def word(found):
        return found.group() if found.group() in ("GO", "QEW") else found.group().capitalize()

    if name.isupper():
        name = re.sub(r"[A-Z][A-Z']+", word, name)
    name = re.sub(r"\s+(?:@|\+|At|AT|at)\s+", " at ", name)
    for found, wanted in ((r"\bOf\b", "of"), (r"\bGo\b", "GO"), ("ParkAndRide", "Park & Ride"),
                          (r"\s+-\s+", ", "), (r"\s+", " ")):
        name = re.sub(found, wanted, name)
    return name.strip()


def minute(seconds):
    return int(seconds) // 60


def cents(amount):
    return round(amount * 100)


def rides(option):
    return [leg for leg in option["legs"] if leg["type"] == "ride"]


def record(day):
    networks, make = [], planner.Network

    def keep():
        networks.append(make())
        return networks[-1]

    planner.Network, planner.osrm_table = keep, ask_once(planner.osrm_table)

    names, agencies, routes, fares, stops = Table(), Table(), Table(), Table(), Table()
    legs, lines, runs = Table(), {}, []   # legs: (route, line, from, board index, depart, to, leave index, arrive)

    def leg_ids(option, network, calls):
        out = []
        for leg in rides(option):
            made = calls[leg["trip_key"]]
            on = next(i for i, c in enumerate(made) if c[0] == leg["from_idx"] and c[2] == leg["depart"])
            off = next(i for i, c in enumerate(made) if i > on and c[0] == leg["to_idx"] and c[1] == leg["arrive"])
            line = tuple(on_map(network.stop_lat[c[0]], network.stop_lon[c[0]]) for c in made)
            lines.setdefault(line, set()).update((on, off))
            route = routes.add((agencies.add(leg["agency"]), leg["route"], leg["route_name"], leg["mode"]))
            out.append(legs.add((route, line, names.add(tidy(leg["from"])), on, minute(leg["depart"]),
                                 names.add(tidy(leg["to"])), off, minute(leg["arrive"]))))
        return out

    def fare_id(option):
        return fares.add((cents(option["transit_fare"]),) + tuple(
            (agencies.add(p["agency"]), cents(p["fare"])) for p in option["fare_parts"]))

    def missed(option):
        return minute(option["backup"]["arrive"]) if option["backup"] else 0

    for time in TIMES:
        result, network = run(day, time, networks)
        options, whole, alone = result["all_options"], result["ride_all"], result["transit_only"]
        told = [w for w in result["warnings"] if not any(known in w for known in SHOWN)]
        if told:
            raise SystemExit("%s: the page has no way to show what the planner warns of:\n- %s" % (
                time, "\n- ".join(told)))
        if len(options) != result["hubs_with_service"] or not all(o["fare_complete"] for o in options):
            raise SystemExit("%s: a stop is missing or has no full fare; the page has no way to show that" % time)
        calls = vehicle_stops(network, {leg["trip_key"] for o in options + [alone or {"legs": []}] for leg in rides(o)})
        plans, place = [], {}
        for o in options:
            place[id(o)] = len(plans)
            stop = stops.add((names.add(tidy(o["hub"])), agencies.add(o["hub_agency"])) + on_map(
                o["hub_lat"], o["hub_lon"]) + (o["ride_km"], int("%.0f" % o["ride_min"]), cents(o["ride_cost"])))
            plans.append([stop, fare_id(o), minute(o["book_by"]), minute(o["arrive"]), missed(o)]
                         + leg_ids(o, network, calls))
        toll = (whole.get("toll_407") or {}).get("cost", 0)
        runs.append({
            "at": int(time[:2]) * 60 + int(time[3:]),
            "stops": result["stops_checked"], "places": result["hubs_checked"],
            "uber": [minute(whole["arrive"]), cents(whole["cost"]), cents(toll)],
            "transit": alone and [minute(alone["leave_by"]), minute(alone["arrive"]), fare_id(alone),
                                  *leg_ids(alone, network, calls)],
            "list": [place[id(o)] for o in result["pareto"]], "plans": plans})
        print("%s  %d stops reach %s" % (time, len(plans), END[0]), flush=True)

    # a vehicle's path once, and only the points that matter: where a plan boards or leaves it, and the bends
    paths, where = [], {}
    for line in sorted(lines, key=len, reverse=True):
        inside = next(((i, at) for i, longer in enumerate(paths) for at in range(len(longer[0]) - len(line) + 1)
                       if longer[0][at:at + len(line)] == line), None)
        if inside is None:
            paths.append((line, set()))
            inside = len(paths) - 1, 0
        where[line] = inside
        paths[inside[0]][1].update(i + inside[1] for i in lines[line])
    drawn = [simplify(line, used) for line, used in paths]

    # the legs by vehicle: many plans sit on the same bus and only board it at a different stop
    vehicles, place = {}, {}
    for n, (route, line, start, on, depart, to, off, arrive) in enumerate(legs):
        path, shift = where[line]
        points = drawn[path]
        vehicles.setdefault((route, path, to, points.index(off + shift), arrive), []).append(
            (n, start, points.index(on + shift), depart))
    for group in vehicles.values():
        for n, *_ in group:
            place[n] = len(place)
    for r in runs:
        for p in r["plans"]:
            p[5:] = [place[n] for n in p[5:]]
        if r["transit"]:
            r["transit"][3:] = [place[n] for n in r["transit"][3:]]

    def steps(path):   # the first point, then the step to each next one
        points = [paths[path][0][i] for i in drawn[path]]
        return [v for a, b in zip([(0, 0)] + points, points) for v in (b[0] - a[0], b[1] - a[1])]

    return {
        "version": result["version"], "made": dt.date.today().isoformat(), "day": day,
        "allow": [round(m) for m in (result["pickup_wait_min"], planner.PLATFORM_S / 60, result["safety_min"])],
        "start": [START[0], *on_map(*START[1:])], "end": [END[0], *on_map(*END[1:])],
        "names": names, "agencies": agencies, "routes": routes, "fares": fares, "stops": stops,
        "paths": [steps(i) for i in range(len(paths))],
        "vehicles": [list(key) + [v for _, *board in group for v in board] for key, group in vehicles.items()],
        "runs": runs}


HEAD = """\
// Recorded by demo/record.py: what trip_hubs.py %(version)s answered on %(made)s for %(day)s. Do not edit by hand.
// Times are minutes after midnight of that day, money is in cents, places are in map units (see record.py).
//   allow     minutes the planner sets aside: for the driver to come, from the car to the stop (at least), to spare
//   fares     [total, [agency, amount], ...]
//   stops     [name, agency, x, y, km by car, minutes by car, price of the ride]
//   routes    [agency, number, name, mode]
//   paths     [x, y, step x, step y, ...]
//   vehicles  [route, path, to, point, arrives, then for each place to board: from, point, departs]; the page numbers
//             the boardings 0, 1, 2 ... in this order, and a plan names its buses and trains by those numbers
//   runs      at, stops in range, the places they make up, uber [arrives, price, toll on top],
//             transit alone [leave by, arrives, fare, boarding, ...], the planner's own list (plans by position),
//             plans [stop, fare, book by, arrives, arrives if you miss it, boarding, ...]
"""


def write(data, path):
    def line(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def block(key, rows):   # a list with one item to a line
        return "%s: [\n%s\n]" % (key, ",\n".join(rows))

    def departure(r):
        rest = ", ".join("%s: %s" % (k, line(v)) for k, v in r.items() if k != "plans")
        return "{%s,\n%s}" % (rest, block("plans", map(line, r["plans"])))

    parts = ["%s: %s" % (k, line(data[k])) for k in ("version", "made", "day", "allow", "start", "end", "agencies")]
    parts += [block(k, map(line, data[k])) for k in ("names", "routes", "fares", "stops", "paths", "vehicles")]
    parts.append(block("runs", map(departure, data["runs"])))
    text = "%swindow.RECORDED = {\n%s};\n" % (HEAD % data, ",\n".join(parts))
    path.write_bytes(text.encode("utf-8"))
    return len(text)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not re.fullmatch(r"\d{4}-\d\d-\d\d", sys.argv[1]):
        raise SystemExit(__doc__)
    os.environ.setdefault("TRIP_PLANNER_QUIET", "1")
    recorded = record(sys.argv[1])
    print("demo/data.js: %d KB" % (write(recorded, HERE / "data.js") // 1024))
