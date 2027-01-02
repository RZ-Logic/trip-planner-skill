# Supporting a new city

The script works anywhere without a region file: when no file covers the origin it discovers feeds
in the MobilityDatabase catalog automatically. A region file makes answers faster, more complete
and better priced. Write one when a city will be planned often.

## 1. Find the feeds

```bash
python scripts/trip_hubs.py --discover --origin "ORIGIN" --dest "DESTINATION" --radius-km 30
```

Check the list against the agencies that actually serve both ends of typical trips:
- Every local bus agency at both ends, plus the regional rail/bus operator.
- If a local agency is missing, search `"<agency> GTFS"`, its open-data portal, and vendor hosts
  (trilliumtransit.com, tmix.se, passio3.com, remix.com, ArcGIS items). See `sources.md`.
- National or intercity feeds (listed separately by `--discover`) are only worth adding if trips
  use them.

## 2. Check each feed

For each URL, confirm the file has service on upcoming dates. A plan run prints each feed's date
range in the `FEEDS` line and a WARNING when a feed has no service on the trip date. Some agencies
publish the *next* period early (Burlington, Niagara). The script keeps the file it downloaded before and
uses it until it ends, but a first run has none: add an older copy from the catalog's version history as a
fallback URL.

## 3. Write `references/regions/<id>.json`

```json
{
  "id": "example",
  "name": "Example metro area",
  "timezone": "America/Chicago",
  "country": "US",
  "dst_rule": "north_america",
  "utc_std_offset_hours": -6,
  "bbox": {"min_lat": 0, "max_lat": 0, "min_lon": 0, "max_lon": 0},
  "pickup_wait_min": 6,
  "notes_file": "example.md",
  "feeds": [
    {"id": "metro", "name": "Metro Transit",
     "urls": ["https://agency.example/gtfs.zip", "https://files.mobilitydatabase.org/mdb-0000/latest.zip"],
     "bbox": {"min_lat": 0, "max_lat": 0, "min_lon": 0, "max_lon": 0}}
  ],
  "ride_pricing": {"label": "UberX estimate", "currency": "USD", "base": 3.0, "per_km": 0.65,
                   "per_min": 0.30, "min_fare": 8.0, "booking_fee": 3.0, "tax": 0.0, "uplift": 1.0,
                   "source": "where the numbers came from, and the date"},
  "flat_fares": {"Metro Transit": {"card": 2.0, "cash": 2.5, "currency": "USD", "note": "adult"}},
  "transfer_rules": {
    "verified": "YYYY-MM-DD",
    "same_agency": {"Metro Transit": {"window_min": 120, "payment": ["card", "cash"]}},
    "pairs": [
      {"from": ["Commuter Rail"], "to": ["Metro Transit"], "window_min": 180, "payment": ["card"],
       "label": "free local ride within 3 h of the rail tap"}
    ]
  }
}
```

Rules:
- `name` in each feed is the label shown in output and the key for `flat_fares`. A key
  `"<agency> <route>"` (for example `"Niagara Region Transit 603"`) prices that route on its own; legs on
  it are a separate fare from the agency's other routes. Fares in two currencies on one journey (a
  cross-border trip) are listed per currency and never added; the journey's fare total is then unknown.
  `approx` (optional) is a short caveat for a fare that is one common price on a distance or zone scale
  (rural operators); it prints as `about X (caveat)`. Prefer a route key for a route with its own price.
  Payment keys: `card`, `contactless`, `cash`, `fare`. A missing `contactless` key prices a bank-card tap
  at the card price; `null` means the agency does not take that payment: the fare or cash price is used, and the
  fare line says so with the start of the entry's `note`. `pay` (optional) is a few words on how to pay (`exact
  cash only`, `app or online only`); it is printed after the fare instead, whatever payment was asked for. Give
  it whenever a payment key is `null`.
- Region `bbox` decides when the file is used: when the origin is inside it (its rate card, time
  zone and fares lead) or the destination is inside it (its feeds load too). Feed `bbox` (from the
  catalog or the feed's `stops.txt`) decides which feeds load for a trip.
- `country` (ISO 3166-1 alpha-2, such as `CA` or `US`): a region file never claims a point that reverse
  geocoding (town level) places in another country, so a box may reach across a border. Such ends get feed
  discovery and a generic ride estimate, and final rides from across the border are left out. Without
  `country`, or offline, the box alone decides.
- `across_border` (optional, with `country`): `[{"name", "outline_source", "outline": [[lat, lon], ...]}]`, the
  land on the other side of a border that runs close to this region's stops. On a trip that stays in the country,
  nobody boards or gets off inside an outline (a coach may pass through), and a WARNING names the stops left out.
  Follow the border line closely where stops stand near it, close the shape on the other side, and test it with
  places on both banks. Only stretches where a listed feed has stops across the line need one.
- `dst_rule` is `north_america`, `eu` or omitted (no daylight saving). It is only used when Python
  has no time zone database (common on Windows). British Columbia, Alberta and Manitoba stopped changing their
  clocks in 2026: omit it there, with `utc_std_offset_hours` -7, -6 and -5.
- `ride_pricing.booking_fee_tiers` (optional) is a list of `[max_km, fee]` pairs. Keep `uplift` at
  1.0 unless real quotes or the operator's published route averages say otherwise (see
  `sources.md` section 4); one quote is not enough to set it. `trip_fee` (optional) is a flat city fee per
  ride, added outside the minimum fare and the uplift. `wait_save` (optional) is `{"range": [low, high],
  "airport_range": [low, high], "max_km": 90}`: what a wait-longer product costs as a share of the estimate,
  printed on the ride-all line. `max_km` is the longest ride it was measured on; longer ones get no range.
- `ride_fee_places` (optional): places where ride-hail apps add a fee, such as airports. `name`; `app` (whose
  amounts they are); `airport` (true: `airport_range` applies); `outline`, a `[[lat, lon], ...]` polygon; and
  `ride_fees`: `{"pickup", "drop_off", "as_of", "until", "source"}`, before tax. Without `ride_fees` the output
  says a fee is likely and its amount unknown. A fee past `until`, or more than a year after `as_of`, is printed
  as old. Optional: `meet` (where to meet the car), `note`, `pickup_min_fare` (a higher minimum fare for rides
  that start there, with its `pickup_min_fare_source`), `terminals`, `between_terminals` and `walk_off`. Draw
  the outline from a map, test it with points on both sides, and say in `outline_source` that it is not the
  app's own zone unless it is.
  - `terminals`: `name`, `lat`, `lon` of each. List them for every airport: a trip that starts or ends on its land
    more than 500 m from all of them gets a warning with their coordinates, because an airport's name is geocoded to
    the middle of the airfield.
  - `between_terminals`: what runs between them ("the free Terminal Link train"), named where a plan has a walk
    from one terminal to another.
  - `walk_off`: pickup points off the place's land, each with `name`, `lat`, `lon`, `verified` (the day the way was
    checked) and `from: {TERMINAL: {"min": minutes to get there, "how": "..."}}`. Each TERMINAL is the name of one of
    the `terminals`, and the one nearest the pickup is used; without a match nothing is printed. None is offered when
    the trip ends on the same land or within 1 km of that point.
- A rate card in `ride_pricing_areas` can have its own `fee_places`, in the same form, for a surcharge only rides
  on that card pay. `"instead_of_out_of_area": true` makes it replace `out_of_area_per_km`, and not apply to a
  ride that stays inside the zone (Uber's flat $5 from Ottawa to Gatineau).
- `transfer_rules` (optional) takes free and credited transfers off the fare. Agency names match a
  feed's `name` or the GTFS `agency_name`. `same_agency`: a second fare on the same agency within
  `window_min` of the first boarding is free. `pairs`: a fare on a `to` agency is free (`action`
  `free`, the default) or the earlier `from` fare is credited back (`refund_from`, for "your local
  fare is refunded when you tap the train"), within `window_min` of the earlier boarding. A credited
  fare, and any leg that rode free on it, covers nothing later: later transfers count from the fare
  that was paid. Optional limits: `payment` (`card`, `cash`), `days` (0 = Monday), `hours`
  (`[["05:30", "10:00"], ...]`, local time of the transfer), `at_stops` (stop-name substrings at the
  transfer point) and `routes` (route short names, on either fare). With `"pass": true` the earlier
  fare is a pass on `routes` (the WEGO 24-hour pass): a later fare is free only when both are on
  those routes, with other legs between them and paying cash too. `paper_only` (agency names) lists agencies with no card readers on board
  (Milton Transit): a card rider pays them in cash, and a leg boarded on their paper transfer follows
  the cash rules at the next change. Without this block, multi-agency fares print
  `(before transfer discounts)`.
- Feeds priced from their own GTFS fare table follow its `transfers` (empty = unlimited; 0, 1 or 2
  changes per fare) and `transfer_duration` (seconds from the first boarding; values under 30 minutes
  are taken as a unit error and ignored). A change is covered only onto a route that fare's
  `fare_rules` rows name (or any route, when a row leaves `route_id` empty). A `transfers` value the
  script cannot read charges every leg and prints `(before transfer discounts)`.
- Mark a broken feed with `"skip": true` and a `notes` explanation; the script warns when it matters.

### Keys for long trips and rural areas (see `ontario.json`)

- `"intercity": true`: an intercity region file. It is loaded with the origin's own region file on trips
  of 50 km or more that start or end inside its `bbox`.
- `holidays`: `[{"date": "YYYY-MM-DD", "name": "...", "stat": true}]`. A feed whose file does not mark them
  gets `"holiday_service": "none" | "sunday" | "saturday"` (default `as_feed`: trust the file), applied on
  the region's statutory dates (`"stat": false` dates are skipped) or, better, on the feed's own
  `holiday_dates` list (agencies differ: one runs on Easter Monday, another stops on Easter Sunday).
  Hub ride and drive traffic and station parking prices use the holidays of the trip's own region files
  only (none with `--region none`). Trips in the Ontario region files (`ontario`, `gtha`) also get the
  Ontario ESA holidays computed for the trip year.
- `exclude_routes`: route ids, short or long names to drop from a feed (a train in the file that is not
  running yet).
- `board_buffer_min`: minutes a rider must be at the stop before a coach or train leaves (VIA, FlixBus,
  Megabus and Ontario Northland use 10). Transfers, book-by times and backups all count it, and the leg
  says "be at the stop by".
- Feeds whose `agency_timezone` keeps another clock (FlixBus publishes UTC) are shifted to the region's
  time automatically. Each run is converted at its own departure time, so evening trips before a clock change
  keep the right hour.
- **Hand-entered timetables** for operators with no public GTFS: a feed with `manual` instead of `urls`:
  `{"agency", "url", "phone", "timezone", "services": {ID: {"days": "1111100", "start", "end", "except": [dates],
  "extra": [dates]}}, "routes": [{"route", "name", "type", "trips": [{"service", "headsign", "stops":
  [[name, lat, lon, "HH:MM"], ...]}]}]}`. The script builds a small GTFS file from it. Add `verified`,
  `source` and `notes` (season, booking, anything assumed). Leave out request-only stops.
  Flag projected times so the planner marks the leg "timetable assumed" and adds a WARNING:
  `"assumed": true` on a service means every date of it uses projected times; feed-level
  `"observed_until": "YYYY-MM-DD"` means dates after it use times assumed from the observed schedule;
  `"assumed_dates": [dates]` lists single dates with projected times (holiday patterns); `"assumed_note"`
  is the short reason the WARNING quotes. `"ended_note"` (any feed) is one sentence added to the "NO service"
  warning once the trip date is past the timetable's last day, such as the page or the number to ask when the bus
  may still run. A trip whose published times look wrong (faster than the road allows) keeps them and gets a
  `"check"` note, which the planner shows as a WARNING on any leg of that trip. A region file's top-level
  `verified` date also warns once it is over six months old.
- `ride_pricing_areas`: ordered `[{"name", "boxes": [bbox, ...], "pricing": {rate card}}]`; the first area
  holding the pickup prices the ride, and `out_of_area_per_km` applies when the ride ends outside its
  boxes. `ride_pricing_outside`: the card for pickups in no area. `taxi_pricing_default`: `{base,
  per_km}` for places without ride-hail.
- `ride_areas`: `[{"name", "lat", "lon", "radius_km", "uber": "yes" | "sparse" | "no", "taxis": [{"name",
  "phone", "note"}], "taxi_rate": {base, per_km} | null, "taxi_wait_min": n, "note"}]`: what a ride
  starting or ending near each place can use. The place where a ride starts decides.
  `"uber": "no"` prices first and final rides from it as a taxi, with no Uber link, and allows 30 minutes
  for it to arrive (`taxi_wait_min` overrides); `"sparse"` adds a WARNING to book ahead. A final ride to a
  `"no"` place is that place's taxi only when it starts in a `"sparse"` place, or in one that no area and
  no `ride_pricing_areas` box covers; otherwise it is ride-hail, with a WARNING about the way back.
- `tools/build_coverage.py` builds the stop maps (and boxes for hand-entered feeds); re-run it after
  changing feeds.

## 4. Write `references/regions/<id>.md`

Cover what timetables cannot show: car-friendly hubs (park and rides, stations with drop-off),
on-demand services with zones and hours, fare and transfer rules, peak-only or weekday-only lines,
projects not yet open, live-departure pages, and known feed quirks. Date every fact.

## 5. Test

Run a known trip at a few times (weekday peak, weekday night, weekend) and compare against the
operator's planner and `--crosscheck`. Add the case to `tests/` if it caught a bug.

## 6. Driving data for a new region (optional)

`drive_plan.py` works anywhere for routes, parking from OpenStreetMap and weather, and for EV
chargers in the US and Canada (NLR, queried with `country=all`). These files make it better in a region:

- `references/driving/traffic.json` `areas`: boxes for the congested cities, so peak factors apply
  there and not on rural roads.
- `references/driving/tolls.json`: the 407 ETR model (zone, direction and time band, priced at the
  entry time) and border bridges and tunnels, with a price per direction and a `canada_side`/`us_side`
  style pair of points to tell the direction. Other toll roads are flagged as unpriced when the
  engine marks them, or when `unpriced_tolls` lists them by position; pricing one needs code in `tolls.py`.
- `references/driving/costs.json` `fuel`: a fuel price source and market coordinates (outside
  Ontario the user passes `--fuel-price`).
- `references/driving/parking.json` `city_layers`: open-data parking layers that answer an ArcGIS
  near-point query, with field mappings to the normalized rule (see `parking.py`).
- `references/driving/parking-places-*.json`: hand-checked tourist spots. Record the season, the
  free lots, the reservation rules, and lots located from OSM, never guessed. Give every priced place (or
  lot) a `rate_year`, and a `rate_until` date when the operator says how long the price is valid. Put lot hours and
  no-overnight rules in the lot's rule as `no_parking` (for example
  `"no_parking": [{"days": [0, 1, 2, 3, 4, 5, 6], "hours": ["00:00", "06:00"], "all_days": true}]`;
  `"days"` defaults to Monday to Friday, `"all_days": true` keeps it on holidays, and
  `"season": ["MM-DD", "MM-DD"]` limits a winter ban), not only in its notes: notes do not affect
  ranking, so a lot that closes during the stay would still count as fitting it.
- `park_and_ride` in the region file, for `trip_hubs.py --access car`: which station agencies have
  free parking and the exceptions. An agency's `stations` list is closed: at its stations OpenStreetMap
  lots never create a hub off the list or beat the listed rule (TTC: Old Mill is not a hub, Wilson keeps
  its weekday rate). Agencies without a list (GO) still use OpenStreetMap lots.
- Parking rule periods in the driving data may carry `"roll_min": n`, which makes the period's `max` a
  rolling maximum: each n-minute block of the stay, from the first charged minute and across midnight,
  costs at most that much (`parking.py` docstring has the full rule schema).

Date every price and keep the source URL with it.
