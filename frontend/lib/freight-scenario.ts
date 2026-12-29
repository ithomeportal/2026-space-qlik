// Freight Market Intelligence: the slider arithmetic. Pure. It applies the reader's own changes to 4 real weeks
// of loads; it predicts nothing. Every load in a group moves by the same percentage.

export interface Segment {
  key: string
  name: string
  loads: number
  revenue: number
  cost: number
  miles: number | null
}

/** Percent changes: cost and sell are per load, volume is the number of loads. */
export interface Levers {
  cost: number
  sell: number
  volume: number
  target: number
}

export interface Totals {
  loads: number
  revenue: number
  cost: number
  profit: number
  margin: number | null
}

const factor = (pct: number) => 1 + pct / 100

export function totals(loads: number, revenue: number, cost: number): Totals {
  return { loads, revenue, cost, profit: revenue - cost, margin: revenue > 0 ? (100 * (revenue - cost)) / revenue : null }
}

export function project(s: Segment, l: Levers): Totals {
  const v = factor(l.volume)
  return totals(s.loads * v, s.revenue * factor(l.sell) * v, s.cost * factor(l.cost) * v)
}

/** The whole company when only this group changes and every other load stays as it was. */
export function companyWith(all: Segment, s: Segment, l: Levers): Totals {
  const p = project(s, l)
  return totals(all.loads - s.loads + p.loads, all.revenue - s.revenue + p.revenue, all.cost - s.cost + p.cost)
}

/** Sell-rate change from today that reaches the target margin at the chosen cost. Volume does not matter. */
export function sellChangeForTarget(s: Segment, l: Levers): number | null {
  if (s.revenue <= 0 || l.target >= 100) return null
  return 100 * ((s.cost * factor(l.cost)) / (1 - l.target / 100) / s.revenue - 1)
}

/** Carrier-cost change from today at which the group earns nothing, at the chosen sell rate. */
export function breakEvenCostChange(s: Segment, l: Levers): number | null {
  return s.cost > 0 ? 100 * ((s.revenue * factor(l.sell)) / s.cost - 1) : null
}

/** The difference of the two numbers AS PRINTED, so $3.46 to $3.80 never reads +$0.35. */
export function shownChange(now: number, then: number, digits: number): number {
  return Number((Number(then.toFixed(digits)) - Number(now.toFixed(digits))).toFixed(digits))
}

export function perMile(amount: number, s: Segment, l: Levers): number | null {
  return s.miles && l.volume > -100 ? amount / (s.miles * factor(l.volume)) : null
}
