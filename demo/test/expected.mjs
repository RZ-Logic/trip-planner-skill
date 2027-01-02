// What the page has to show, worked out from the recording a second time, independently of the page's own code.
// The head of data.js says what each number in it is.

const two = (n) => String(n).padStart(2, '0');
const time = (min) => `${two(Math.floor(min / 60) % 24)}:${two(min % 60)}`;
const exact = (cents) => `$${Math.floor(cents / 100)}.${two(cents % 100)}`;
const COUNT = ['none', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight'];
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

// Whole dollars, in whole cents all the way: 26.50 goes to 26 and 27.50 to 28, as the planner prints them.
function dollars(cents) {
  const down = Math.floor(cents / 100), rest = cents % 100;
  return rest > 50 || (rest === 50 && down % 2) ? down + 1 : down;
}

// For each stop, how many others are no later, no dearer and no more changes, without being equal on all three.
function beatenBy(stops) {
  const groups = new Map();
  for (const s of stops) {
    const key = [s.minute, s.dollars, s.vehicles].join();
    groups.set(key, (groups.get(key) || 0) + 1);
  }
  const all = [...groups].map(([key, n]) => [...key.split(',').map(Number), n]);
  return stops.map((s) => all.reduce((sum, [minute, price, vehicles, n]) => sum
    + (minute <= s.minute && price <= s.dollars && vehicles <= s.vehicles ? n : 0), 0) - groups.get([s.minute, s.dollars, s.vehicles].join()));
}

// What a visitor reads about a stop that nothing beats.
function verdict(s, listed, uber, alone, aloneFare) {
  const mark = listed.findIndex((l) => l.plan === s.plan);
  if (mark >= 0) return `It is stop ${'ABCDEFGH'[mark]} on the planner’s list.`;
  const saved = uber - s.cents, ahead = alone - s.minute;
  if (5 * saved < uber) return `The planner still leaves it out: it asks for a fifth off the Uber’s price, and this takes off ${exact(saved)}.`;
  if (ahead <= 0) return `The planner still leaves it out: transit alone gets you there ${ahead < 0 ? 'sooner' : 'at the same time'}${aloneFare < s.cents ? ', for less.' : '.'}`;
  if (ahead < 10) return `The planner still leaves it out: it asks for a 10-minute lead over transit alone, and this has ${ahead}.`;
  const near = listed.find((l) => l.minute <= s.minute + 3 && l.cents <= s.cents + Math.max(100, uber / 20));
  if (!near) return 'no reason';
  const name = near.name === s.name ? 'another stop of this name' : near.name, many = (n, word) => `${n} ${word}${n > 1 ? 's' : ''}`;
  const time = near.minute < s.minute ? `${many(s.minute - near.minute, 'minute')} sooner`
    : near.minute > s.minute ? `${many(near.minute - s.minute, 'minute')} later` : 'as early';
  const price = near.dollars < s.dollars ? `$${s.dollars - near.dollars} cheaper`
    : near.dollars > s.dollars ? `$${near.dollars - s.dollars} dearer` : 'the same price';
  const changes = near.vehicles < s.vehicles ? `, ${many(s.vehicles - near.vehicles, 'fewer change')}`
    : near.vehicles > s.vehicles ? `, ${many(near.vehicles - s.vehicles, 'more change')}` : '';
  return `${time}, ${price}${changes}` === 'as early, the same price' ? `It ties with ${name}, which is on the planner’s list.`
    : `The planner ranks ${name} ahead of it: ${time}, ${price}${changes}.`;
}

// The place a visitor picked, at another hour: the same stop, or the closest one if that is within 200 m, or none.
// On the map a kilometre is 305 units.
export function samePlace(picked, hour) {
  const metres = (s) => (s.id === picked.id ? -1 : Math.hypot(s.x - picked.x, s.y - picked.y) / 0.305);
  const [closest] = [...hour.stops].sort((a, b) => metres(a) - metres(b));
  return metres(closest) <= 200 ? closest : null;
}

export function expected(data) {
  const boardings = data.vehicles.flatMap(([route, , to, , arrives, ...rest]) => {
    const [agency, number, name, mode] = data.routes[route];
    const label = mode === 'train' ? `${data.agencies[agency] === 'GO Transit' ? 'GO' : data.agencies[agency]} train, ${name}` : `${data.agencies[agency]} ${number}`;
    return Array.from({ length: rest.length / 3 }, (_, i) => ({ agency, label, mode, to: data.names[to], arrives, departs: rest[i * 3 + 2] }));
  });

  return data.runs.map((run) => {
    const [uberArrives, uber] = run.uber;
    const alone = run.transit ? run.transit[1] : Infinity, aloneFare = run.transit && data.fares[run.transit[2]][0];
    const stops = run.plans.map(([stop, fare, book, minute, missed, ...legs], plan) => {
      const [name, agency, x, y, km, min, ride] = data.stops[stop];
      const [paid, ...parts] = data.fares[fare];
      return { plan, id: stop, name: data.names[name], agency: data.agencies[agency], x, y, km, min, ride, parts, book, minute, missed,
        legs: legs.map((i) => boardings[i]), vehicles: legs.length, cents: ride + paid, dollars: dollars(ride + paid) };
    });
    const listed = run.list.map((i) => stops[i]), beaten = beatenBy(stops), full = dollars(uber);

    const cards = stops.map((s, i) => {
      // the parts of a fare follow the trip: a vehicle of the same agency as the one before it is on the same part
      let part = -1;
      const extra = s.legs.map((leg, n) => {
        if (n && leg.agency === s.legs[n - 1].agency) return 'no extra fare';
        part += 1;
        if (s.parts[part]?.[0] !== leg.agency) return 'no such part';
        return s.parts[part][1] ? exact(s.parts[part][1]) : 'no extra fare';
      });
      const less = full - s.dollars;
      return {
        stop: [s.name, `Get out at · ${s.agency}`],
        verdict: beaten[i] ? `${beaten[i]} ${beaten[i] > 1 ? 'stops beat it They are' : 'stop beats it It is'} lit up: no later, no dearer and no more changes.`
          : `Nothing beats it ${verdict(s, listed, uber, alone, aloneFare)}`,
        figures: [
          `Price $${s.dollars} ${less > 0 ? `$${less} less than Uber` : less < 0 ? `$${-less} more than Uber` : 'same as Uber'}`,
          `Arrive ${time(s.minute)} ${s.minute - uberArrives} min after Uber`,
          `Changes ${s.vehicles > 1 ? `${s.vehicles - 1} ${COUNT[s.vehicles]} vehicles` : `None one ${s.legs[0].mode}`}`],
        steps: [
          `by ${time(s.book)} Book the Uber ${s.km} km, ${s.min} min, about $${dollars(s.ride)}`,
          ...s.legs.map((leg, n) => `${time(leg.departs)} ${leg.label} to ${leg.to}, ${extra[n]}`),
          `${time(s.minute)} ${data.end[0]}`],
        miss: s.missed ? `Miss the ${time(s.legs[0].departs)} and you arrive at ${time(s.missed)}.` : '',
      };
    });

    const late = stops.filter((s) => s.minute >= alone).length, dear = stops.filter((s) => s.dollars > full).length;
    const after = stops.filter((s) => s.minute - run.at >= 225).length;       // the chart ends 225 minutes after leaving
    return {
      at: run.at, time: time(run.at),
      top: [[`$${full}`, time(uberArrives)], run.transit ? [exact(aloneFare), time(alone)] : ['not at this hour'], [`${stops.length} stops to choose from`]],
      planner: `It checked all ${run.places} places to get out and picked ${COUNT[listed.length]}.`,
      stops, beaten, cards, listed,
      table: stops.map((s, i) => [s.name, s.agency, `${s.km} km`, `$${s.dollars}`, time(s.minute), String(s.vehicles - 1), String(beaten[i])]),
      list: listed.map((s, i) => ['ABCDEFGH'[i], s.name, `$${s.dollars} ${time(s.minute)}`, s.vehicles > 2 ? `${s.vehicles - 1} changes` : s.vehicles > 1 ? '1 change' : 'no change']),
      facts: [
        ...(run.transit ? [`${late} get you there no sooner than transit alone.`] : []),
        `${dear} cost more than staying in the Uber.`,
        `${beaten.filter((n) => !n).length} have nothing that beats them.`,
        `${listed.length} are on the planner’s list. It counts prices within $${dollars(Math.max(100, uber / 20))} of each other as equal, and drops stops that save less than a fifth of the Uber’s price${run.transit ? ' or gain less than 10 minutes on transit alone' : ''}.`,
        ...(after > 1 ? [`${after} arrive after the right edge of the chart and are drawn on it.`] : after ? ['1 arrives after the right edge of the chart and is drawn on it.'] : []),
      ],
    };
  });
}

// The paragraph that says where the numbers come from.
export function source(data) {
  const date = (iso) => { const [year, month, day] = iso.split('-').map(Number); return `${day} ${MONTHS[month - 1]} ${year}`; };
  const nine = data.runs.find((run) => run.at === 21 * 60), [come, walk, spare] = data.allow;
  return `trip-planner ${data.version} worked out every trip here, from ${data.start[0]} to ${data.end[0]}, on ${date(data.made)} from the agencies’ published timetables. `
    + `At 21:00 it found ${String(nine.stops).replace(/(?=(\d{3})+$)\B/g, ',')} stops within reach of a ride. Stops close together count as one, which makes ${nine.places} places, and from ${nine.plans.length} of them transit still gets you there. `
    + `Each trip allows ${come} minutes for the driver to come, at least ${walk} to reach the stop and ${spare} to spare. `
    + `No price here includes a toll: if the driver takes Highway 407 on an Uber all the way at 21:00, that adds about $${dollars(nine.uber[2])} or more.`;
}
